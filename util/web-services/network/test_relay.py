"""Exercise the relay policy without making connections to the test addresses."""
from ipaddress import IPv4Address
from struct import pack_into
import unittest
from relay import allowed

def packet(dst, port, proto=6, flags=0, src='10.0.2.15'):
    frame = bytearray(60)
    frame[12:15] = b'\x08\x00\x45'
    pack_into('!HHH', frame, 16, 40, 0, flags)
    frame[23] = proto
    frame[26:30] = IPv4Address(src).packed
    frame[30:34] = IPv4Address(dst).packed
    pack_into('!H', frame, 36, port)
    return bytes(frame)

class Policy(unittest.TestCase):
    def test_web(self):
        for port in (80,443):
            self.assertTrue(allowed(packet('1.1.1.1',port,flags=0x4000)))
            self.assertFalse(allowed(packet('1.1.1.1',port,17)))
        self.assertFalse(allowed(packet('1.1.1.1',22)))

    def test_dns(self):
        for proto in (6,17):
            self.assertTrue(allowed(packet('10.0.2.3',53,proto)))
            self.assertFalse(allowed(packet('1.1.1.1',53,proto)))

    def test_nonpublic(self):
        for ip in ('127.0.0.1','10.1.2.3','10.0.2.2','10.0.2.3','192.168.1.1',
                   '172.16.0.1','169.254.169.254','100.64.0.1','224.0.0.1','0.0.0.0'):
            self.assertFalse(allowed(packet(ip,80)),ip)

    def test_malformed(self):
        for flags in (1,0x2000,0x8000):
            self.assertFalse(allowed(packet('1.1.1.1',80,flags=flags)))
        self.assertFalse(allowed(packet('1.1.1.1',80,src='10.0.2.16')))
        self.assertFalse(allowed(packet('1.1.1.1',80)[:43]))
        self.assertFalse(allowed('text'))

if __name__ == '__main__':
    unittest.main()
