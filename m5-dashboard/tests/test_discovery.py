import errno
import unittest
from unittest import mock

from bridge.discovery import (
    COMPLETION_EVENT_PREFIX,
    CompletionBeacon,
    DISCOVERY_QUERY,
    DISCOVERY_RESPONSE_PREFIX,
    DISCOVERY_SOCKET_RETRY_SECONDS,
    DiscoveryResponder,
    build_discovery_response,
    build_completion_event,
)


class DiscoveryTests(unittest.TestCase):
    def test_protocol_constants_are_ascii_and_versioned(self):
        self.assertEqual(DISCOVERY_QUERY, b"M5DASH_DISCOVER_V1")
        self.assertEqual(DISCOVERY_RESPONSE_PREFIX, "M5DASH_BRIDGE_V1")

    def test_response_contains_http_port_only(self):
        self.assertEqual(build_discovery_response(8765), b"M5DASH_BRIDGE_V1|8765")

    def test_rejects_invalid_port(self):
        with self.assertRaises(ValueError):
            build_discovery_response(0)

    def test_completion_beacon_contains_no_token_or_task_content(self):
        self.assertEqual(COMPLETION_EVENT_PREFIX, "M5DASH_EVENT_V1|completion|")
        self.assertEqual(build_completion_event("codex"), b"M5DASH_EVENT_V1|completion|codex")
        with self.assertRaises(ValueError):
            build_completion_event("unknown")

    def test_beacon_targets_only_recent_authenticated_clients(self):
        beacon = CompletionBeacon(port=42101)
        beacon.note_client("127.0.0.1")
        beacon.note_client("192.168.1.20")
        sock = mock.MagicMock()
        with mock.patch("bridge.discovery.socket.socket", return_value=sock):
            sent = beacon.notify("claude")
        self.assertEqual(sent, 1)
        sock.sendto.assert_called_once_with(
            b"M5DASH_EVENT_V1|completion|claude", ("192.168.1.20", 42101)
        )

    def test_no_route_on_reply_keeps_listening_for_another_request(self):
        responder = DiscoveryResponder("127.0.0.1", 8766, 8765)
        client = ("192.168.1.20", 42100)
        sock = mock.MagicMock()
        sock.__enter__.return_value = sock
        sock.recvfrom.return_value = (DISCOVERY_QUERY, client)

        def send_reply(_response, _address):
            if sock.sendto.call_count == 1:
                raise OSError(errno.EHOSTUNREACH, "No route to host")
            responder.stop()

        sock.sendto.side_effect = send_reply
        with mock.patch("bridge.discovery.socket.socket", return_value=sock) as factory:
            with self.assertLogs("bridge.discovery", level="WARNING") as logs:
                responder.run()

        factory.assert_called_once()
        sock.sendto.assert_has_calls([mock.call(responder.response, client)] * 2)
        sock.__exit__.assert_called_once()
        self.assertIn("No route to host", logs.output[0])

    def test_reopens_socket_after_bind_and_receive_failures(self):
        responder = DiscoveryResponder("127.0.0.1", 8766, 8765)
        client = ("192.168.1.20", 42100)
        bind_failure, read_failure, recovered = [mock.MagicMock() for _ in range(3)]
        for sock in (bind_failure, read_failure, recovered):
            sock.__enter__.return_value = sock
        bind_failure.bind.side_effect = OSError(errno.EADDRNOTAVAIL, "Address unavailable")
        read_failure.recvfrom.side_effect = OSError(errno.ENETDOWN, "Network is down")
        recovered.recvfrom.return_value = (DISCOVERY_QUERY, client)
        recovered.sendto.side_effect = lambda *_: responder.stop()

        with mock.patch("bridge.discovery.socket.socket", side_effect=[bind_failure, read_failure, recovered]):
            with mock.patch.object(responder._stop_event, "wait") as retry:
                with self.assertLogs("bridge.discovery", level="WARNING"):
                    responder.run()

        self.assertEqual(retry.call_args_list, [mock.call(DISCOVERY_SOCKET_RETRY_SECONDS)] * 2)
        recovered.sendto.assert_called_once_with(responder.response, client)
        for sock in (bind_failure, read_failure, recovered):
            sock.__exit__.assert_called_once()


if __name__ == "__main__":
    unittest.main()
