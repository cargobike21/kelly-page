"""Exercise the APX bridge without a Linux USB device, a radio, or a listener."""
import argparse
import asyncio
from contextlib import ExitStack
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import apx_data as codec
import kelly_apx as apx
import kelly_bridge as bridge


LOCAL = '192.0.2.2'
GATEWAY = '198.51.100.1'
FRAME = bytes.fromhex('056412c40100020093c9c03c02063c03063c04063c01066c6b')


def backend():
    return apx.Backend(apx.Config(interface='usb0', local_ip=LOCAL, gateway=GATEWAY, transmit=True))


class RouteTests(unittest.TestCase):
    def test_cli_is_opt_in_and_requires_explicit_source(self):
        parser = argparse.ArgumentParser()
        apx.add_args(parser)
        default = apx.from_args(parser.parse_args(['--apx-config', ''])).config
        self.assertFalse(default.transmit)
        self.assertFalse(default.interface)
        for args in (['--apx-enable-tx'], ['--apx-enable-tx', '--apx-interface', 'usb0']):
            with self.subTest(args=args), self.assertRaises(ValueError):
                apx.from_args(parser.parse_args(args))

    def test_route_requires_observed_usb_id_assigned_source_and_specific_fib_entry(self):
        identity = {'interface': 'usb0', 'driver': 'rndis_host', 'motorola_descriptor_hint': True,
                    'usb': {'vendor_id': '0cad', 'product_id': '1034', 'product': 'Motorola APX Series Radio'},
                    'operstate': 'up', 'carrier': '1'}
        addr = [{'addr_info': [{'family': 'inet', 'local': LOCAL}]}]
        route = [{'dev': 'usb0', 'dst': GATEWAY, 'gateway': '192.0.2.3'}]
        default_uplink = [{'dev': 'eth0', 'dst': 'default'}]
        wrong_id = dict(identity, usb={**identity['usb'], 'product_id': 'ffff'})
        cases = [
            ('missing hardware', [], [], False),
            ('another Motorola RNDIS product', [wrong_id], [], False),
            ('wrong driver', [dict(identity, driver='usbnet')], [], False),
            ('source moved', [identity], [[]], False),
            ('uplink selected', [identity], [addr, [{'dev': 'eth0'}]], False),
            ('wider route', [identity], [addr, route, [{'dev': 'usb0', 'dst': '198.51.100.0/24'}]], False),
            ('APX default in separate table', [identity],
             [addr, route, route, [*default_uplink, {'dev': 'usb0', 'dst': 'default', 'table': 123}]], False),
            ('ip unavailable', [identity], [FileNotFoundError()], False),
            ('host route and separate uplink', [identity], [addr, route, route, default_uplink], True),
        ]
        for name, devices, outputs, expected in cases:
            replies = [item if isinstance(item, Exception) else json.dumps(item) for item in outputs]
            with self.subTest(name=name), patch.object(apx.apx_usb_probe, 'interface_inventory', return_value=devices), \
                    patch.object(apx.subprocess, 'check_output', side_effect=replies) as query:
                self.assertEqual(backend()._route()['ready'], expected)
                if expected:
                    commands = [call.args[0] for call in query.call_args_list]
                    self.assertTrue(any('fibmatch' in cmd for cmd in commands))
                    self.assertTrue(any('all' in cmd and 'default' in cmd for cmd in commands))

    def test_station_config_file_used_only_without_cli_settings(self):
        import tempfile
        from pathlib import Path
        parser = argparse.ArgumentParser()
        apx.add_args(parser)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'apx.json'
            good = {'interface': 'bnep0', 'local_ip': LOCAL, 'radio_id': 1234567, 'gateway': '192.0.2.1',
                    'bt_address': '00:1B:44:11:3A:B7', 'transmit': True}
            path.write_text(json.dumps(good))
            config = apx.from_args(parser.parse_args(['--apx-config', str(path)])).config
            self.assertEqual((config.interface, config.gateway, config.bt_address, config.transmit),
                             ('bnep0', '192.0.2.1', '00:1B:44:11:3A:B7', True))
            # explicit CLI settings win over the file
            cli = apx.from_args(parser.parse_args(['--apx-config', str(path), '--apx-interface', 'usb0'])).config
            self.assertEqual((cli.interface, cli.bt_address), ('usb0', ''))
            for bad in ({**good, 'extra': 1}, {**good, 'bt_address': 'nope'}, {**good, 'transmit': True, 'interface': ''}):
                path.write_text(json.dumps(bad))
                self.assertFalse(apx.from_args(parser.parse_args(['--apx-config', str(path)])).config.interface)
            path.write_text('{not json')
            self.assertFalse(apx.from_args(parser.parse_args(['--apx-config', str(path)])).config.interface)

    def test_bluetooth_pan_identity_replaces_usb_check_and_keeps_route_checks(self):
        mac = '00:1B:44:11:3A:B7'
        nap = '00001116-0000-1000-8000-00805f9b34fb'
        def prop(t, v):
            return {'type': t, 'data': v}
        good_bt = [prop('b', True), prop('s', 'bnep0'), prop('s', nap)]
        addr = [{'addr_info': [{'family': 'inet', 'local': LOCAL}]}]
        route = [{'dev': 'bnep0', 'dst': GATEWAY, 'gateway': '192.168.132.1'}]
        default_uplink = [{'dev': 'eth0', 'dst': 'default'}]
        cases = [
            ('PAN disconnected', [prop('b', False), prop('s', 'bnep0'), prop('s', nap)], False),
            ('other interface', [prop('b', True), prop('s', 'bnep1'), prop('s', nap)], False),
            ('not NAP role', [prop('b', True), prop('s', 'bnep0'), prop('s', '00001115-0000-1000-8000-00805f9b34fb')], False),
            ('busctl unavailable', [FileNotFoundError()], False),
            ('APX default route', good_bt + [addr, route, route, [*default_uplink, {'dev': 'bnep0', 'dst': 'default'}]], False),
            ('host route only', good_bt + [addr, route, route, default_uplink], True),
        ]
        for name, outputs, expected in cases:
            replies = [item if isinstance(item, Exception) else json.dumps(item) for item in outputs]
            bt = apx.Backend(apx.Config(interface='bnep0', local_ip=LOCAL, gateway=GATEWAY, transmit=True, bt_address=mac))
            with self.subTest(name=name), patch.object(apx.apx_usb_probe, 'interface_inventory') as usb, \
                    patch.object(apx.subprocess, 'check_output', side_effect=replies):
                self.assertEqual(bt._route()['ready'], expected)
                usb.assert_not_called()
        with self.assertRaises(ValueError):
            apx.Config(interface='bnep0', bt_address='not-a-mac')


class ExchangeTests(unittest.IsolatedAsyncioTestCase):
    async def test_expired_session_is_distinct_from_unsupported_family_and_sends_nothing(self):
        device = backend()
        device.capabilities = int(codec.Capability.DNP3)
        device.negotiated_at = apx.time.monotonic() - 121
        with patch.object(device, 'exchange', new_callable=AsyncMock) as exchange:
            with self.assertRaises(apx.SessionExpiredError):
                await device.send('dnp3', FRAME.hex())
            exchange.assert_not_called()
            device.negotiated_at = apx.time.monotonic()
            with self.assertRaises(ValueError) as caught:
                await device.send('kelly', '00')
            self.assertNotIsInstance(caught.exception, apx.SessionExpiredError)
            exchange.assert_not_called()

    async def test_transmission_route_and_family_gates(self):
        radio = backend()
        default = apx.Backend(apx.Config())
        with patch.object(default, '_route') as unused_route, patch.object(apx.socket, 'socket') as sock:
            with self.assertRaises(ValueError):
                await default.hello()
            unused_route.assert_not_called()
            with patch.object(radio, '_route', return_value={'ready': False, 'reason': 'wrong route'}):
                with self.assertRaises(ValueError):
                    await radio.hello()
            with self.assertRaises(ValueError):
                await radio.send('dnp3', FRAME.hex())
            radio.capabilities = int(codec.Capability.DNP3)
            radio.negotiated_at = apx.time.monotonic() - 121
            with self.assertRaises(ValueError):
                await radio.send('dnp3', FRAME.hex())
            sock.assert_not_called()

    def wire(self, stack, device, answers):
        loop = asyncio.get_running_loop()
        stack.enter_context(patch.object(device, '_route', return_value={'ready': True}))
        # The same test runs on Windows, which lacks the Linux socket option.
        stack.enter_context(patch.object(apx.socket, 'SO_BINDTODEVICE', 25, create=True))
        sock = stack.enter_context(patch.object(apx.socket, 'socket')).return_value.__enter__.return_value
        tx = stack.enter_context(patch.object(loop, 'sock_sendall', new_callable=AsyncMock))
        rx = stack.enter_context(patch.object(loop, 'sock_recv', new=AsyncMock(side_effect=answers)))
        return sock, tx, rx

    async def test_hello_requires_matching_welcome(self):
        device = backend()
        hello = codec.hello(10, codec.Capability.DNP3)
        other = codec.hello(11, codec.Capability.DNP3)
        wrong_ack = codec.Packet(codec.Kind.ACK, 12, hello.sequence)
        answers = [b'invalid', codec.encode(wrong_ack),
                   codec.encode(codec.welcome(13, other, codec.Capability.DNP3)),
                   codec.encode(codec.welcome(14, hello, codec.Capability.DNP3))]
        with ExitStack() as stack:
            sock, tx, rx = self.wire(stack, device, answers)
            result = await device.exchange(hello)
            tx.assert_awaited_once_with(sock, codec.encode(hello))
            self.assertEqual(rx.await_count, len(answers))
            sock.bind.assert_called_once_with((LOCAL, device.config.port))
            sock.connect.assert_called_once_with((GATEWAY, device.config.port))
        self.assertTrue(result['ok'])
        self.assertEqual(result['negotiated_families'], int(codec.Capability.DNP3))
        self.assertIsNone(result['delivered_to_recipient'])

    async def test_ack_is_only_gateway_receipt_and_is_correlated(self):
        device = backend()
        device.capabilities = int(codec.Capability.DNP3)
        device.negotiated_at = apx.time.monotonic()
        request = codec.Packet(codec.Kind.DNP3, 123, payload=FRAME)
        other = codec.Packet(codec.Kind.DNP3, 124, payload=FRAME)
        good = codec.encode(codec.ack(456, request))
        malformed = good[:6] + b'\x00\x01' + good[8:] + b'x'  # ACK must have an empty payload.
        answers = [malformed, codec.encode(codec.ack(457, other)), good]
        with ExitStack() as stack:
            _, tx, rx = self.wire(stack, device, answers)
            stack.enter_context(patch.object(apx.secrets, 'randbelow', return_value=122))
            result = await device.send('dnp3', FRAME.hex())
            self.assertEqual(rx.await_count, len(answers))
            self.assertEqual(tx.await_args.args[1], codec.encode(request))
            with self.assertRaises(ValueError):
                await device.send('dnp3', FRAME.hex())
            tx.assert_awaited_once()
        self.assertTrue(result['ok'])
        self.assertIsNone(result['delivered_to_recipient'])
        self.assertIsNone(result['read_by_recipient'])

    async def test_hello_timeout_clears_old_capabilities_and_never_retries(self):
        device = backend()
        device.capabilities = int(codec.Capability.DNP3)
        device.negotiated_at = apx.time.monotonic()
        with ExitStack() as stack:
            _, tx, _ = self.wire(stack, device, [asyncio.TimeoutError()])
            result = await device.hello()
            tx.assert_awaited_once()
        self.assertFalse(result['ok'])
        self.assertFalse(device.capabilities)
        self.assertIsNone(result['delivered_to_recipient'])

    async def test_socket_failure_clears_stale_negotiation_status(self):
        device = backend()
        device.capabilities = int(codec.Capability.DNP3)
        device.negotiated_at = apx.time.monotonic()
        with ExitStack() as stack:
            _, tx, _ = self.wire(stack, device, [OSError('USB detached')])
            with self.assertRaises(OSError):
                await device.hello()
            tx.assert_awaited_once()
        self.assertFalse(device.capabilities)
        self.assertNotEqual(device.last_result, 'sent_waiting_for_correlated_reply')

    async def test_busy_and_rate_limit_preserve_active_session(self):
        device = backend()
        device.capabilities = int(codec.Capability.DNP3)
        device.negotiated_at = apx.time.monotonic()
        device.last_send = device.negotiated_at
        device.last_result = 'gateway_codec_negotiated'
        with patch.object(device, '_route') as unused_route:
            async with device.lock:
                with self.assertRaises(ValueError):
                    await device.send('dnp3', FRAME.hex())
            with self.assertRaises(ValueError):
                await device.send('dnp3', FRAME.hex())
            self.assertEqual(device.capabilities, int(codec.Capability.DNP3))
            self.assertEqual(device.last_result, 'gateway_codec_negotiated')
            unused_route.assert_not_called()


class HttpTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, path='hello', *, token='unit-test', peer='127.0.0.1',
                      headers=None, body=b'{}', allowed=True, method='POST'):
        hub = SimpleNamespace(args=SimpleNamespace(token=token), apx_transmit_allowed=Mock(return_value=allowed),
                              apx=SimpleNamespace(hello=AsyncMock(return_value={'ok': True}),
                                                  send=AsyncMock(return_value={'ok': True}),
                                                  status=AsyncMock(return_value={'ok': True})))
        values = {'host': 'localhost:8025', 'origin': 'http://localhost:8025', 'x-kelly-apx': '1',
                  'x-kelly-token': 'unit-test', 'content-length': str(len(body))}
        values.update(headers or {})
        fields = ''.join(f'{key}: {value}\r\n' for key, value in values.items() if value is not None)
        request = f'{method} /api/apx/{path} HTTP/1.1\r\n{fields}\r\n'.encode('latin-1') + body
        reader = asyncio.StreamReader()
        reader.feed_data(request)
        reader.feed_eof()
        writer = MagicMock()
        writer.get_extra_info.side_effect = lambda key, *args: (peer, 12345) if key == 'peername' else None
        writer.drain = AsyncMock()
        await bridge.handle(reader, writer, hub)
        response = b''.join(c.args[0] for c in writer.write.call_args_list)
        head, encoded = response.split(b'\r\n\r\n', 1)
        return int(head.split()[1]), json.loads(encoded), hub

    async def test_header_token_origin_and_entitlement_gate_both_posts(self):
        for path in ('hello', 'send'):
            for case in ({'headers': {'x-kelly-token': 'wrong'}}, {'headers': {'x-kelly-apx': None}},
                         {'headers': {'origin': 'https://example.test'}}, {'allowed': False},
                         {'token': '', 'peer': '192.0.2.55'}):
                with self.subTest(path=path, case=case):
                    status, result, hub = await self.request(path, **case)
                    self.assertEqual(status, 403)
                    self.assertFalse(result['ok'])
                    hub.apx.hello.assert_not_awaited()
                    hub.apx.send.assert_not_awaited()

    async def test_bad_json_and_wrong_shape_are_rejected(self):
        for path, body, headers in [('hello', b'xx', {}), ('hello', b'[]', {}), ('hello', b'{"x":1}', {}),
                                    ('hello', b'{}', {'transfer-encoding': 'chunked'}),
                                    ('hello', b'{}', {'content-length': '2000'}),
                                    ('hello', b'{}', {'content-length': '6'}),
                                    ('send', b'{"family":"sstv"}', {})]:
            with self.subTest(path=path, body=body, headers=headers):
                status, result, hub = await self.request(path, body=body, headers=headers)
                self.assertEqual(status, 400)
                self.assertFalse(result['ok'])
                hub.apx.hello.assert_not_awaited()
                hub.apx.send.assert_not_awaited()

    async def test_origin_matches_transport_and_tokenless_access_requires_local_host(self):
        for case in (
                {'headers': {'origin': 'https://localhost:8025'}},
                {'headers': {'origin': 'http://['}},
                {'headers': {'x-kelly-token': 'unité'}},
                {'token': '', 'headers': {'host': 'untrusted.example', 'origin': 'http://untrusted.example'}},
        ):
            with self.subTest(case=case):
                status, _, hub = await self.request(**case)
                self.assertEqual(status, 403)
                hub.apx.hello.assert_not_awaited()
        status, _, hub = await self.request(token='', headers={'x-kelly-token': None})
        self.assertEqual(status, 200)
        hub.apx.hello.assert_awaited_once()

    async def test_status_never_transmits_and_valid_request_dispatches(self):
        status, _, hub = await self.request('status', method='GET', allowed=False)
        self.assertEqual(status, 200)
        hub.apx.status.assert_awaited_once()
        hub.apx.hello.assert_not_awaited()
        hub.apx.send.assert_not_awaited()
        status, _, hub = await self.request('send', body=json.dumps({'family': 'dnp3', 'hex': FRAME.hex()}).encode())
        self.assertEqual(status, 200)
        hub.apx.send.assert_awaited_once_with('dnp3', FRAME.hex())

    def test_hub_requires_gateway_entitlement_and_unexpired_session(self):
        for expired, entitled, expected in ((True, True, False), (False, False, False), (False, True, True)):
            with self.subTest(expired=expired, entitled=entitled), patch.object(bridge, 'expired', return_value=expired), \
                    patch.object(bridge.kelly_ent, 'check', return_value=entitled) as check:
                self.assertEqual(bridge.Hub.apx_transmit_allowed(None), expected)
                if not expired:
                    self.assertEqual(check.call_args.args[0], 'p25.gateway')


if __name__ == '__main__':
    unittest.main()
