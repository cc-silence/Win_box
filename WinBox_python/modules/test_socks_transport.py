"""SOCKS 握手边界：分片、认证、远程 DNS 和失败清理。"""
import unittest
from unittest.mock import patch
from modules.socks_transport import connect_via_socks


class FakeSocket:
    def __init__(self, response):
        self.response = bytearray(response)
        self.sent = []
        self.closed = False
        self.timeout = None

    def recv(self, size):
        result = bytes(self.response[:1])
        del self.response[:1]
        return result

    def sendall(self, data):
        self.sent.append(data)

    def settimeout(self, timeout):
        self.timeout = timeout

    def close(self):
        self.closed = True


class SocksTransportTests(unittest.TestCase):
    def test_fragmented_reply_and_remote_dns(self):
        connection = FakeSocket(b'\x05\x00\x05\x00\x00\x01' + b'\x00' * 6)
        with patch('modules.socks_transport.socket.create_connection', return_value=connection), patch('modules.socks_transport.socket.getaddrinfo') as dns:
            self.assertIs(connect_via_socks('socks5h://localhost:9150','catalog.fixture.invalid',443), connection)
            dns.assert_not_called()
        self.assertIn(b'catalog.fixture.invalid', connection.sent[1])
        self.assertFalse(connection.closed)

    def test_username_password_and_ipv6_reply(self):
        connection = FakeSocket(b'\x05\x02\x01\x00\x05\x00\x00\x04' + b'\x00' * 18)
        with patch('modules.socks_transport.socket.create_connection', return_value=connection):
            connect_via_socks('socks5h://user:p%3Dass@localhost:9150','::1',443)
        self.assertEqual(connection.sent[1], b'\x01\x04user\x05p=ass')
        self.assertEqual(connection.sent[2][3],4)

    def test_socks4a_domain(self):
        connection = FakeSocket(b'\x00\x5a' + b'\x00' * 6)
        with patch('modules.socks_transport.socket.create_connection', return_value=connection), patch('modules.socks_transport.socket.getaddrinfo') as dns:
            connect_via_socks('socks4a://localhost:1080','catalog.fixture.invalid',80)
            dns.assert_not_called()
        self.assertTrue(connection.sent[0].endswith(b'catalog.fixture.invalid\x00'))

    def test_rejection_and_truncated_reply_close_socket(self):
        for reply in (b'\x05\xff', b'\x05', b'\x05\x00\x05\x05\x00\x01', b'\x05\x02\x01\x01'):
            connection = FakeSocket(reply)
            proxy = 'socks5h://u:p@localhost:1080' if reply.startswith(b'\x05\x02') else 'socks5h://localhost:1080'
            with self.subTest(reply=reply), patch('modules.socks_transport.socket.create_connection', return_value=connection):
                with self.assertRaises(OSError):
                    connect_via_socks(proxy,'catalog.fixture.invalid',443)
                self.assertTrue(connection.closed)

    def test_total_handshake_deadline(self):
        connection = FakeSocket(b'\x05\x00')
        with patch('modules.socks_transport.socket.create_connection', return_value=connection), patch('modules.socks_transport.time.monotonic', side_effect=[0,2]):
            with self.assertRaises(TimeoutError):
                connect_via_socks('socks5h://localhost:1080','catalog.fixture.invalid',443,timeout=1)
        self.assertTrue(connection.closed)


if __name__ == '__main__':
    unittest.main()
