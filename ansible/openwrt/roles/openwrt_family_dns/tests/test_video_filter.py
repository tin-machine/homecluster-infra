"""Run with the router's nDPI / Scapy packages; no network access is required."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import ssl
import sys
import unittest
from unittest.mock import patch

from scapy.layers.dns import DNS, DNSQR, DNSRR
from scapy.layers.inet import IP, TCP, UDP
from scapy.layers.l2 import Ether

FILES = Path(__file__).resolve().parents[1] / 'files'
sys.path.insert(0, str(FILES))
loader = importlib.machinery.SourceFileLoader('family_video_filter', str(FILES / 'family-video-filter'))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)
CLIENT, RESOLVER, PEER = '192.0.2.4', '192.0.2.1', '198.51.100.2'
MAC, AP = '02:00:00:00:00:04', '02:00:00:00:00:01'


def tls_hello(host):
    buffer = ssl.MemoryBIO()
    client = ssl.create_default_context().wrap_bio(ssl.MemoryBIO(), buffer, server_hostname=host)
    try:
        client.do_handshake()
    except ssl.SSLWantReadError:
        pass
    return buffer.read()


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(client=CLIENT, mac=MAC, interface='br-test', start_hour=21, resolvers={RESOLVER})
        self.events = []
        self.obs = app.Observer(self.cfg, lambda **event: self.events.append(event))
        self.changes = self.enterContext(patch.object(app, 'replace_item'))

    def test_tls_and_client_scope(self):
        for host, sport, expected in [('rr.test.googlevideo.com', 32123, 'video_flows'),
                                      ('googlevideo.com.example.org', 32124, 'other_flows'),
                                      ('classroom.google.com', 32125, 'other_flows')]:
            packet = (Ether(src=MAC, dst=AP) / IP(src=CLIENT, dst=PEER) /
                      TCP(sport=sport, dport=443, flags='PA') / tls_hello(host))
            self.obs.packet(bytes(packet), 100)
            self.assertEqual(self.changes.call_args.args[0], expected)
            self.changes.reset_mock()
            packet[Ether].src = '02:00:00:00:00:55'
            self.obs.packet(bytes(packet), 101)
            self.changes.assert_not_called()

    def test_quic_if_fixture_supplied(self):
        fixture = Path(__file__).with_name('synthetic-quic.json')
        if not fixture.exists():
            self.skipTest('provide an offline QUIC Initial for rr.test.googlevideo.com')
        for datagram in json.loads(fixture.read_text()):
            packet = (Ether(src=MAC, dst=AP)/IP(src=CLIENT,dst=PEER)/
                      UDP(sport=41001,dport=443)/bytes.fromhex(datagram))
            self.obs.packet(bytes(packet), 120)
        self.assertEqual(self.changes.call_args.args[:2], ('video_flows', f'{PEER} . udp . 41001'))

    def test_dns_query_reply_rotation_and_shared_address(self):
        for name, address, category in [('rr.test.googlevideo.com', '1.1.1.1', 'video_ips'),
                                        ('rr.test.googlevideo.com', '1.0.0.1', 'video_ips'),
                                        ('classroom.google.com', '1.0.0.1', 'shared_ips')]:
            q = DNS(id=44, qd=DNSQR(qname=name))
            reply = DNS(id=44, qr=1, qd=q.qd, an=[DNSRR(rrname=name, rdata=address, ttl=60),
                                                  DNSRR(rrname='unrelated.invalid', rdata='8.8.8.8', ttl=60)])
            self.obs.dns(bytes(q), True, RESOLVER, 43000, 'udp', 100)
            self.obs.dns(bytes(reply), False, RESOLVER, 43000, 'udp', 101)
            self.changes.assert_called_once_with(category, address, 60)
            self.assertEqual(self.events[-1]['kind'], 'dns_reply')
            self.changes.reset_mock()
            self.obs.dns(bytes(reply), False, RESOLVER, 43000, 'udp', 101)
            self.changes.assert_not_called()
            self.obs.dns(bytes(q), True, PEER, 43000, 'udp', 100)
            self.obs.dns(bytes(reply), False, PEER, 43000, 'udp', 101)
            self.changes.assert_not_called()

    def test_segmented_tcp_dns(self):
        raw = bytes(DNS(qd=DNSQR(qname='test.example.org')))
        msg = len(raw).to_bytes(2, 'big') + raw
        key = (True, RESOLVER, 40000)
        args = (True, RESOLVER, 40000, 'tcp', 100)
        self.obs.tcp_dns(key, 9, 2, b'', 100, args)
        self.obs.tcp_dns(key, 10, 16, msg[:10], 100, args)
        self.obs.tcp_dns(key, 20, 16, msg[10:], 101, args)
        self.assertEqual([e['name'] for e in self.events], ['test.example.org'])

    def test_multiple_intervals_and_utc_midnight(self):
        cfg = dict(self.cfg, windows=[[465, 705], [960, 990], [1275, 375]])
        lines = [s.split(' enforce ')[1] for s in app.rules(cfg).splitlines() if ' enforce ' in s]
        self.assertEqual(lines, [
            'meta hour >= "22:45:00" counter drop',
            'meta hour < "02:45:00" counter drop',
            'meta hour >= "07:00:00" meta hour < "07:30:00" counter drop',
            'meta hour >= "12:15:00" meta hour < "21:15:00" counter drop',
        ])
        for windows in ([], [[67, 67]], [[0, 1440]]):
            with self.assertRaises(ValueError):
                app.rules(dict(self.cfg, windows=windows))

    def test_firewall_schedule_and_priority(self):
        rules = app.rules(self.cfg)
        self.assertIn('hour >= "12:00:00" meta hour < "21:00:00"', rules)
        self.assertIn('hook forward priority -10', rules)
        self.assertIn('ip daddr != @shared_ips', rules)
        self.assertIn('ip saddr != @shared_ips', rules)
        self.assertIn('oifname "br-test" ip daddr 192.0.2.4', rules)


if __name__ == '__main__':
    unittest.main()
