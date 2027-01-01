# Optional shared VHD library

The Web Edition defaults to local files. This example adds a shared library
for a trusted group. Anyone who can use the service can read, rename, replace
or delete shared disks. Restrict access at your reverse proxy. Origin checking
does not authenticate users. Back up the state directory.

## Setup

1. Add `<meta name="marty-vhd-library" content="enabled">` in the Web Edition
   page head. Serve it over HTTPS with the normal cross-origin isolation headers.
2. Use Python 3.10+ on Linux. From the repository root generate the geometry
   list from the same XT-IDE table used by the browser and run the tests.

   ```sh
   sed -nE 's/.*DriveGeometry::new\(([0-9]+), ([0-9]+), ([0-9]+), 1, 512\).*/\1\/\2\/\3/p' crates/lib/marty_core/src/devices/hdc/at_formats.rs | sort -u > util/web-services/saves/geometry.txt
   python3 -B util/web-services/saves/test_server.py
   ```

3. Install `server.py` and `geometry.txt` under `/opt/marty-disks/` and the
   provided service unit under `/etc/systemd/system/`. Add the following
   settings under `[Service]` in a drop-in, changing the example origin.
   The templates setting is optional. Supply your own fixed VHDs at
   `/library/<id>.vhd` in a separate read-only directory. The example uses
   `/library/demo.vhd`. Use stable lower-case IDs. Reserve the prefix `saved-`
   for user disks.

   ```ini
   [Service]
   Environment="MARTY_ORIGINS=https://marty.example.org"
   Environment='MARTY_TEMPLATES={"demo":"Demo disk"}'
   ```

4. Run `systemctl daemon-reload` and `systemctl enable --now marty-disks`.
   Proxy GET and POST for `/api/disks` and its subpaths to 127.0.0.1 port
   8182. Preserve Origin, Content-Encoding and X-VHD-* headers, allow 1 MiB
   requests and disable caching. Do not expose the service directly.

## Use

Boot a template or upload a local VHD. Shut down the guest, then choose
**Media → Save VHD to Library**. Reopen the saved disk to update it under
its existing name or save a separate copy. The launcher also offers Rename
and Delete for saved entries. A stale tab cannot replace a newer version.
Use **Save as new** to preserve changes after a conflict.

The server keeps compressed VHDs in /var/lib/marty-disks. It validates the
completed upload before publishing it. Defaults allow 256 disks and 4 GiB
of compressed storage with 2 GiB free space reserved. Client changes remain
in memory until saved or downloaded.
