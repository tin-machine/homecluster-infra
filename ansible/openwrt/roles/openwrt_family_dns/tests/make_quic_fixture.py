"""Emit synthetic client datagrams for the on-device test; requires aioquic."""
import json
import sys
from aioquic.quic.configuration import QuicConfiguration
from aioquic.quic.connection import QuicConnection

configuration = QuicConfiguration(is_client=True, server_name='rr.test.googlevideo.com', alpn_protocols=['h3'])
connection = QuicConnection(configuration=configuration)
connection.connect(('192.0.2.1', 443), now=0)
json.dump([packet.hex() for packet, _ in connection.datagrams_to_send(now=0)], sys.stdout)
