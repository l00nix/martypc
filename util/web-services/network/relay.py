"""WebSocket to per-session, outbound-only guest networking."""
import asyncio
import os
from ipaddress import IPv4Address
from pathlib import Path
import struct
import websockets

GUEST = IPv4Address("10.0.2.15").packed
DNS = IPv4Address("10.0.2.3").packed
sessions = 0

def allowed(frame):
    if not isinstance(frame, bytes) or not 42 <= len(frame) <= 1514:
        return False
    if frame[12:14] == b"\x08\x06":
        return (frame[14:20] == b"\0\1\x08\0\6\4" and frame[20:22] in (b"\0\1", b"\0\2")
                and frame[28:32] == GUEST and frame[38:42] in (DNS,b"\x0a\0\2\2"))
    # No IP options, source routing or fragments. Only the private DNS
    # endpoint and public HTTP(S) destinations are reachable by guests.
    if frame[12:15] != b"\x08\x00\x45" or frame[26:30] != GUEST:
        return False
    length, _, flags = struct.unpack_from("!HHH",frame,16)
    if flags & 0xbfff or length < 28 or length > len(frame)-14:
        return False
    dst = IPv4Address(frame[30:34])
    port = int.from_bytes(frame[36:38],"big")
    proto = frame[23]
    if proto == 6 and length < 40:
        return False
    if frame[30:34] == DNS:
        return proto in (6,17) and port == 53
    return (proto == 6 and port in (80,443) and dst.is_global and not dst.is_multicast
            and not dst.is_reserved and not dst.is_loopback and not dst.is_link_local)

async def inbound(ws,proc):
    async for frame in ws:
        if allowed(frame):
            proc.stdin.write(struct.pack("!H",len(frame)) + frame)
            await proc.stdin.drain()

async def outbound(ws,proc):
    while True:
        n = int.from_bytes(await proc.stdout.readexactly(2),"big")
        await ws.send(await proc.stdout.readexactly(n))

async def session(ws):
    global sessions
    if ws.path != "/net" or sessions >= 12:
        await ws.close(1013)
        return
    sessions += 1
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(str(Path(__file__).with_name("nat")),
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE)
        tasks = [asyncio.create_task(fn(ws,proc)) for fn in (inbound,outbound)]
        try:
            await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
    finally:
        sessions -= 1
        if proc and proc.returncode is None:
            proc.terminate()
            await proc.wait()

async def main():
    async with websockets.serve(session,"127.0.0.1",8181,compression=None,
            max_size=1514,max_queue=16,close_timeout=2,ping_timeout=90,
            origins=os.environ["MARTY_ORIGINS"].split()):
        await asyncio.Future()

if __name__=="__main__":
    asyncio.run(main())
