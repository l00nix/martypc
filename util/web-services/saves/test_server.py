"""Run after generating geometry.txt as described in README.md."""
import gzip
import json
import struct
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
import server


def disk():
    size = 615 * 4 * 26 * 512
    f = bytearray(512)
    struct.pack_into(">8sIIQ", f, 0, b"conectix", 2, 65536, 2**64-1)
    struct.pack_into(">QQHBBI", f, 40, size, size, 615, 4, 26, 2)
    struct.pack_into(">I", f, 64, ~sum(f) & 0xffffffff)
    return gzip.compress(bytes(size) + f, compresslevel=1)


class Storage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        server.ORIGINS = {"https://marty.example.org"}
        server.BUILTINS = {"example", "system-disk", "martypc-default"}
        server.ROOT = Path(cls.temp.name)
        cls.http = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.data = disk()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.temp.cleanup()

    def post(self, name, data, expected, offset=0, token="", size=None, origin="https://marty.example.org", **headers):
        conn = HTTPConnection(*self.http.server_address)
        conn.request("POST", "/api/disks", data, {"Origin":origin, "X-VHD-Name":name,
            "X-VHD-Size":str(size or len(data)), "X-VHD-Offset":str(offset), "X-VHD-ID":token, **headers})
        res = conn.getresponse()
        body = json.loads(res.read())
        conn.close()
        self.assertEqual(res.status, expected, body)
        return body

    def manage(self, slug, action, expected, version="", name="", confirm="", origin="https://marty.example.org"):
        conn = HTTPConnection(*self.http.server_address)
        conn.request("POST", "/api/disks/" + slug, b"", {
            "Origin": origin, "X-VHD-Action": action, "X-VHD-Version": version,
            "X-VHD-Name": name, "X-VHD-Confirm": confirm})
        res = conn.getresponse()
        body = json.loads(res.read())
        conn.close()
        self.assertEqual(res.status, expected, body)
        return body

    def test_manage(self):
        for slug in server.BUILTINS:
            for action in ("rename", "delete"):
                self.manage(slug, action, 403)
        self.post("Lab", self.data, 201)
        self.post("Other", self.data, 201)
        v = server.version(server.catalog()["lab"].stat())
        self.manage("lab", "rename", 403, v, "Renamed", origin="https://example.org")
        self.manage("lab", "rename", 400, v, "../escape")
        self.manage("lab", "rename", 409, v, "Example")
        self.manage("lab", "rename", 409, v, "OTHER")
        self.manage("lab", "delete", 400, v)
        self.manage("lab", "delete", 400, v, confirm="Other")
        token = self.post("Pending", self.data[:400], 202, size=len(self.data))["id"]
        self.manage("lab", "rename", 409, v, "pending")
        self.post("Pending", self.data[400:], 201, 400, token, len(self.data))
        renamed = self.manage("lab", "rename", 200, v, "My setup")
        self.assertNotIn("lab", server.catalog())
        self.assertEqual(server.catalog()["my-setup"].read_bytes(), self.data)
        self.post("Lab", self.data, 201)
        self.manage("lab", "delete", 409, v, confirm="Lab")
        self.manage("my-setup", "delete", 200, renamed["version"], confirm="My setup")
        self.assertNotIn("my-setup", server.catalog())
        self.assertEqual(server.catalog()["other"].read_bytes(), self.data)

    def test_create_only(self):
        token = self.post("First copy", self.data[:900], 202, size=len(self.data))["id"]
        self.assertNotIn("first-copy", server.catalog())
        self.post("First copy", self.data[900:], 400, 900, "invalid", len(self.data))
        self.post("FIRST COPY", self.data, 409)
        self.post("First copy", self.data[900:], 201, 900, token, len(self.data))
        self.post("first-copy", self.data, 409)
        self.assertEqual(server.catalog()["first-copy"].read_bytes(), self.data)

    def test_overwrite(self):
        name = "Workspace"
        original = self.post(name, self.data, 201)
        path = server.catalog()["workspace"]
        headers = {"X-VHD-Action":"overwrite", "X-VHD-Version":original["version"]}
        changed = gzip.compress(b"x" + gzip.decompress(self.data)[1:], compresslevel=1)
        self.post(name, changed, 400, **headers)
        headers["X-VHD-Confirm"] = name
        self.post(name, changed, 403, origin="https://example.org", **headers)
        for slug in server.BUILTINS:
            self.post(slug, changed, 403, **{**headers, "X-VHD-Confirm":slug})
        self.post(name, changed[:-4], 400, **headers)
        token = self.post(name, changed[:200], 202, size=len(changed), **headers)["id"]
        self.assertEqual(path.read_bytes(), self.data)
        self.post(name, changed[200:], 400, 200, token, len(changed))
        self.assertEqual(path.read_bytes(), self.data)
        result = self.post(name, changed[200:], 200, 200, token, len(changed), **headers)
        self.assertEqual(path.read_bytes(), changed)
        self.assertNotEqual(original["version"], result["version"])
        self.post(name, self.data, 409, **headers)
        self.assertEqual(path.read_bytes(), changed)
        headers["X-VHD-Version"] = result["version"]
        result = self.post(name, self.data, 200, **headers)
        self.assertEqual(path.read_bytes(), self.data)
        headers["X-VHD-Version"] = result["version"]
        token = self.post(name, changed[:200], 202, size=len(changed), **headers)["id"]
        self.manage("workspace", "rename", 200, result["version"], "Moved")
        self.post(name, changed[200:], 409, 200, token, len(changed), **headers)
        self.assertFalse(path.exists())
        self.assertEqual(server.catalog()["moved"].read_bytes(), self.data)
        self.assertFalse(list(server.ROOT.glob(".part-*")))

    def test_rejected(self):
        self.post("EXAMPLE", self.data, 409)
        self.post("System Disk", self.data, 409)
        self.post("../escape", self.data, 400)
        self.post("Other site", self.data, 403, origin="https://example.org")
        for data in (b"bad", self.data[:-1], self.data*2, gzip.compress(b"bad footer")):
            self.post("Corrupt", data, 400)
        self.assertNotIn("corrupt", server.catalog())


if __name__ == "__main__":
    unittest.main()
