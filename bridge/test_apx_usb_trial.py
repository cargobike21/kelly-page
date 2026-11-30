import contextlib
import io
import json
import socket
import unittest
from unittest.mock import MagicMock, patch

import apx_usb_trial as trial


class TrialTests(unittest.TestCase):
    argv = ['trial', '--interface', 'usb0', '--local-ip', '209.244.223.2',
            '--gateway', '192.0.2.1', '--send-once']

    def invoke(self, route='usb0', addresses=True, packets=None):
        address = [{'addr_info': [{'local': '209.244.223.2'}]}] if addresses else []
        sock = MagicMock()
        sock.__enter__.return_value = sock
        sock.recvfrom.side_effect = packets or socket.timeout
        output = io.StringIO()
        with patch('sys.argv', self.argv), contextlib.redirect_stdout(output), \
             contextlib.redirect_stderr(io.StringIO()), \
             patch.object(trial.subprocess, 'check_output', side_effect=[json.dumps(address), json.dumps([{'dev': route}])]), \
             patch.object(trial.secrets, 'token_hex', return_value='0123456789abcdef'), \
             patch.object(trial.socket, 'SO_BINDTODEVICE', 25, create=True), \
             patch.object(trial.socket, 'socket', return_value=sock):
            try:
                code = trial.main()
            except SystemExit as error:
                code = error.code
        return code, sock, output.getvalue()

    def test_wrong_route_never_sends(self):
        code, sock, _ = self.invoke(route='eth0')
        self.assertEqual(code, 2)
        sock.sendto.assert_not_called()

    def test_unassigned_source_never_sends(self):
        code, sock, _ = self.invoke(addresses=False)
        self.assertEqual(code, 2)
        sock.sendto.assert_not_called()

    def test_exact_nonce_and_source_confirm_reply(self):
        payload = b'KPAPX1:0123456789abcdef'
        code, sock, output = self.invoke(packets=[(payload, ('192.0.2.1', 47025))])
        self.assertEqual(code, 0)
        sock.sendto.assert_called_once_with(payload, ('192.0.2.1', 47025))
        sock.bind.assert_called_once_with(('209.244.223.2', 47025))
        sock.setsockopt.assert_called_once_with(socket.SOL_SOCKET, 25, b'usb0\x00')
        self.assertIn('matching_reply', output)

    def test_wrong_source_or_nonce_does_not_confirm_delivery(self):
        payload = b'KPAPX1:0123456789abcdef'
        code, sock, output = self.invoke(packets=[
            (payload, ('192.0.2.9', 47025)),
            (payload, ('192.0.2.1', 47026)),
            (b'wrong nonce', ('192.0.2.1', 47025)), socket.timeout()])
        self.assertEqual(code, 2)
        sock.sendto.assert_called_once()
        self.assertNotIn('"event": "matching_reply"', output)
        self.assertIn('no_matching_reply', output)


if __name__ == '__main__':
    unittest.main()
