# Optional NE2000 networking in Web Edition

This experimental device implements the NE2000 register subset used by the
ELKS ne0 driver on an 8-bit XT bus. It is off by default. Each connected tab
sends guest Ethernet frames to a separate libslirp process through a
same-origin WebSocket. It requires no shared disk library.

## Trusted lab setup

1. Use a trusted, access-controlled HTTPS site. An origin allowlist alone
   does not authenticate users. Guest traffic can consume host resources
   and reach the public Internet from the server's address.
2. On Linux install a C compiler, libslirp development headers and Python
   3 with websockets 10.4. From this directory run the following commands.

   ```sh
   python3 -B test_relay.py
   cc -O2 -Wall -Werror -o nat nat.c -lslirp
   ```

3. Install nat and relay.py together in /opt/marty-net and install the
   provided systemd unit in /etc/systemd/system. Add a service drop-in with
   `Environment="MARTY_ORIGINS=https://marty.example.org"` under `[Service]`.
   Substitute your origin. Run `systemctl daemon-reload` and
   `systemctl enable --now marty-net`.
4. Forward WebSocket upgrades for /net to 127.0.0.1 port 8181. Add
   `<meta name="marty-ne2000" content="enabled">` to the page head.
   The device attaches on XT-IDE profiles at 320h, IRQ 5, with 16 KiB of RAM.

For an ELKS image with NE2000 support set `ne0=5,0x320,,0x12` in /bootopts
and start networking on ne0. Use 10.0.2.15/24, gateway 10.0.2.2 and DNS
10.0.2.3. The relay accepts DNS to that resolver and public IPv4 TCP on
ports 80 and 443. There is no inbound forwarding or Ethernet bridge.
Check name resolution and load an HTTP page from the guest. The service
limits concurrent connections to 12. Other drivers and 16-bit transfers
have not been tested.
