"""Shared saved VHDs behind the LAN nginx server."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
import json
import os
import re
import secrets
import time
import shutil
import struct
import zlib

ROOT = Path("/var/lib/marty-disks")
ORIGINS = set(os.environ.get("MARTY_ORIGINS", "").split())
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9 _-]{0,47}")
GEOMETRIES = set(Path(__file__).with_name("geometry.txt").read_text().splitlines())
MIB = 1024**2
WRITER = Lock()
UPLOADS = {}


def key(name):
    return re.sub(r"[ _-]+", "-", name.lower()).strip("-")


# Static VHDs are hosted by the web server, outside the writable directory.
TEMPLATES = json.loads(os.environ.get("MARTY_TEMPLATES", "{}"))
for slug, label in TEMPLATES.items():
    if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", slug) or slug.startswith("saved-")
            or slug != key(slug) or not NAME.fullmatch(label)):
        raise ValueError("Invalid built-in VHD identifier or name")
BUILTINS = {"martypc-default", *TEMPLATES, *(key(label) for label in TEMPLATES.values())}


def catalog():
    return {key(p.name[:-7]): p for p in sorted(ROOT.glob("*.vhd.gz"))
            if NAME.fullmatch(p.name[:-7]) and key(p.name[:-7]) not in BUILTINS
            and not p.is_symlink() and p.is_file()}


def version(stat):
    # Reject stale actions if a name has since been reused on another PC.
    return f"{stat.st_ino:x}-{stat.st_ctime_ns:x}"


def unavailable(name, disks, current=None):
    slug = key(name)
    return (slug in BUILTINS or (slug != current and slug in disks)
            or any(key(item[0]) == slug for item in UPLOADS.values()))


def valid_footer(size, f):
    if size < 1024 or size % 512 or f[:8] != b"conectix":
        return False
    if struct.unpack_from(">IQ", f, 12) != (65536, 2**64 - 1):
        return False
    length, c, h, s, kind, checksum = struct.unpack_from(">QHBBII", f, 48)
    return (kind == 2 and length == size - 512 and c*h*s*512 <= length
            and f"{c}/{h}/{s}" in GEOMETRIES
            and checksum == (~sum(f[:64] + f[68:]) & 0xffffffff))


def publish(temp, name, replace):
    # Bound expansion and reject partial or concatenated gzip streams.
    stream = zlib.decompressobj(31)
    total, tail = 0, b""
    temp.seek(0)
    while chunk := temp.read(65536):
        while chunk:
            block = stream.decompress(chunk, MIB)
            if stream.unused_data:
                raise ValueError
            total += len(block)
            if total > 560*MIB:
                raise ValueError
            tail = (tail + block)[-512:]
            chunk = stream.unconsumed_tail
    if not stream.eof or not valid_footer(total, tail):
        raise ValueError
    os.fsync(temp.fileno())
    dest = ROOT / (name + ".vhd.gz")
    if replace:
        # Same filesystem. Readers always see one complete, validated image.
        os.replace(temp.name, dest)
    else:
        os.link(temp.name, dest)  # create-only, never clobber an existing entry
    sync_directory()


def discard(temp):
    try:
        temp.close()
    finally:
        Path(temp.name).unlink(missing_ok=True)


def sync_directory():
    fd = os.open(ROOT, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def expire():
    for token, (_, _, temp, deadline, _) in list(UPLOADS.items()):
        if deadline < time.monotonic():
            del UPLOADS[token]
            discard(temp)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(45)

    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        disks = catalog()
        if self.path == "/api/disks":
            return self.reply(200, {"templates": TEMPLATES, "saved": {k: v.name[:-7] for k, v in disks.items()}})
        path = disks.get(self.path.removeprefix("/api/disks/"))
        if not path:
            return self.reply(404, "Disk unavailable.")
        try:
            src = path.open("rb")
        except FileNotFoundError:
            return self.reply(404, "Disk unavailable. Refresh the launcher.")
        with src:
            self.send_response(200)
            self.send_header("X-VHD-Version", version(os.fstat(src.fileno())))
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(os.fstat(src.fileno()).st_size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            shutil.copyfileobj(src, self.wfile)

    def manage(self, slug):
        action = self.headers.get("X-VHD-Action")
        if slug in BUILTINS:
            return self.reply(403, "Built-in disks are protected.")
        if action not in ("rename", "delete"):
            return self.reply(400, "Choose Rename or Delete.")
        with WRITER:
            expire()
            disks = catalog()
            path = disks.get(slug)
            if not path:
                return self.reply(404, "This saved disk is no longer available. Reload the launcher.")
            if self.headers.get("X-VHD-Version") != version(path.stat()):
                return self.reply(409, "The disk changed on another PC. Reload the launcher and try again.")
            if action == "delete":
                if self.headers.get("X-VHD-Confirm") != path.name[:-7]:
                    return self.reply(400, "Confirm the exact disk name before deleting.")
                path.unlink()
                sync_directory()
                return self.reply(200, {"deleted": slug})
            name = self.headers.get("X-VHD-Name", "").strip()
            if not NAME.fullmatch(name):
                return self.reply(400, "Use a valid disk name.")
            if unavailable(name, disks, slug):
                return self.reply(409, "That name is already in use. Choose a new name.")
            # All writes to this private directory share WRITER, including uploads.
            dest = ROOT / (name + ".vhd.gz")
            if dest != path:
                if os.path.lexists(dest):
                    return self.reply(409, "That name is already in use. Choose a new name.")
                path.rename(dest)
                sync_directory()
            return self.reply(200, {"id": key(name), "name": name, "version": version(dest.stat())})

    def do_POST(self):
        if self.headers.get("Origin") not in ORIGINS:
            return self.reply(403, "Open the internal MartyPC site to manage disks.")
        if self.path != "/api/disks":
            match = re.fullmatch(r"/api/disks/([a-z0-9-]{1,48})", self.path)
            if not match:
                return self.reply(404, "Unknown disk.")
            try:
                return self.manage(match[1])
            except OSError:
                return self.reply(500, "Could not confirm the change. Reload the launcher to check the library.")
        name = self.headers.get("X-VHD-Name", "").strip()
        if not NAME.fullmatch(name):
            return self.reply(400, "Choose a name with 1–48 letters, numbers, spaces, underscores or dashes.")
        action = self.headers.get("X-VHD-Action", "create")
        expected = self.headers.get("X-VHD-Version")
        if action == "overwrite":
            if key(name) in BUILTINS:
                return self.reply(403, "Built-in disks are protected.")
            if not expected or self.headers.get("X-VHD-Confirm") != name:
                return self.reply(400, "Confirm the selected disk before overwriting.")
        elif action != "create" or expected is not None:
            return self.reply(400, "Invalid save action.")
        # The LAN reverse proxy accepts requests of at most 1 MiB each.
        values = [self.headers.get(h, "") for h in ("Content-Length", "X-VHD-Size", "X-VHD-Offset")]
        if not all(re.fullmatch("[0-9]{1,9}", n) for n in values):
            return self.reply(400, "Missing upload information.")
        length, size, offset = map(int, values)
        if not (1 <= length <= MIB and offset + length <= size <= 561*MIB):
            return self.reply(413, "Invalid upload size.")
        token = self.headers.get("X-VHD-ID", "")
        data = self.rfile.read(length)
        if len(data) != length:
            return self.reply(400, "Incomplete upload.")
        if not WRITER.acquire(timeout=15):
            return self.reply(503, "Another disk is being saved. Please retry.")
        temp = None
        try:
            expire()
            if offset:
                entry = UPLOADS.get(token)
                if (not entry or entry[:2] != (name, size) or entry[2].tell() != offset
                        or entry[4] != expected):
                    return self.reply(400, "Upload interrupted. Save again.")
                temp = UPLOADS.pop(token)[2]

            # Recheck on every part, including the final one under the writer lock.
            disks = catalog()
            slug = key(name)
            previous = None
            if expected:
                previous = disks.get(slug)
                if (not previous or previous.name[:-7] != name
                        or version(previous.stat()) != expected):
                    return self.reply(409, "This disk changed or was removed. Save a new copy to keep your work.")
            if not offset:
                if unavailable(name, disks, slug if previous else None):
                    return self.reply(409, "That name is already in use or a save is in progress.")
                if len(UPLOADS) >= 4:
                    return self.reply(503, "Library busy. Please try again in two minutes.")
                reserved = size + sum(item[1] for item in UPLOADS.values())
                other = [p for p in disks.values() if p != previous]
                pending = sum(item[4] is None for item in UPLOADS.values())
                if (len(other) + pending >= 256 or
                        sum(p.stat().st_size for p in other) + reserved > 4096*MIB
                        or shutil.disk_usage(ROOT).free < 2048*MIB + reserved):
                    return self.reply(507, "Library storage is full. Use Download VHD instead.")
                token = secrets.token_hex(24)
                temp = NamedTemporaryFile(dir=ROOT, prefix=".part-", delete=False)
            temp.write(data)
            if temp.tell() < size:
                UPLOADS[token] = (name, size, temp, time.monotonic() + 120, expected)
                temp = None
                return self.reply(202, {"id": token})
            publish(temp, name, previous is not None)
            discard(temp)
            temp = None
            saved_version = version((ROOT / (name + ".vhd.gz")).stat())
        except (ValueError, zlib.error):
            return self.reply(400, "Invalid or incomplete fixed VHD.")
        except FileExistsError:
            return self.reply(409, "Choose a new name.")
        except OSError:
            return self.reply(500, "Could not confirm the save. Check the library or download your disk.")
        finally:
            try:
                if temp is not None:
                    discard(temp)
            finally:
                WRITER.release()
        return self.reply(200 if expected else 201, {"id": slug, "name": name, "version": saved_version})


if __name__ == "__main__":
    # Only this service writes to the state directory.
    for temp in ROOT.glob(".part-*"):
        if temp.is_file():
            temp.unlink()
    ThreadingHTTPServer(("127.0.0.1", 8182), Handler).serve_forever()
