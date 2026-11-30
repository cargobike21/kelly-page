"""Persistent APX socket and HTTP tests. All datagrams stay in memory."""
import argparse
import asyncio
from contextlib import ExitStack
from dataclasses import replace
import json
import random
import string
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, patch
import zlib

import apx_data as codec
import kelly_apx as apx
import kelly_bridge as bridge


FRAME = bytes.fromhex('056412c40100020093c9c03c02063c03063c04063c01066c6b')
START = bytes.fromhex('a553010b000014000000f00001f003000100010000000174657374c8af')
DATA = bytes.fromhex('a553020d000d0a4b46207061796c6f61641ce9')
GATEWAY = '198.51.100.1'
LOCAL = '192.0.2.2'
SMALL_FAMILIES = codec.Capability.SSTV | codec.Capability.WEATHER_SHORT | codec.Capability.SMALL_RESULT
DICTIONARY_FAMILIES = SMALL_FAMILIES | codec.Capability.WEATHER_DICTIONARY
WEATHER_SHORT = bytes.fromhex('a553060c0a020512d68783033031')  # wx from 1234567, XID 12


def weather_result(body=b'{"app":"wx","place":"Test Repeater"}'):
    return (b'KF\x01\x04\x01' + len(body).to_bytes(4, 'big') + zlib.crc32(body).to_bytes(4, 'big') +
            b'\0\0\0' + zlib.compress(body, level=9))


def dictionary_weather(note_size=240):
    noise = ''.join(random.Random(7).choices(string.ascii_letters + string.digits, k=750))
    weather = dict(app='wx', place='Test Repeater', lat=-26.5, lon=153.1, via='APX test', sent=12345,
                   now=dict(t=25, feels=23, hum=48, rain=0, code=0, day=1, wind=8, dir=45, gust=12),
                   sun=['05:00', '18:00'], days=[['Sat', 0, 21, 25, 1, 0, 5, 45, 1]],
                   hours=[[12, 24, 0, 1, 1], [13, 25, 0, 1, 1]], note=noise[:note_size])
    body = json.dumps(weather, separators=(',', ':')).encode()
    standard = weather_result(body)
    wire = codec.encode_small_result(standard, dictionary=True)
    assert wire[4] == 2 and len(wire) < len(standard)
    return wire, standard, body


class SocketTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.loop = asyncio.get_running_loop()
        self.device = apx.PersistentBackend(apx.Config(interface='usb0', local_ip=LOCAL, gateway=GATEWAY,
                                                       transmit=True, radio_id=1234567, timeout=1))
        self.incoming = asyncio.Queue()
        self.outgoing = asyncio.Queue()
        patches = ExitStack()
        self.addCleanup(patches.close)
        # Replace the bridge's module binding only. Windows' event loop still
        # needs the real socket.socket type for its internal wakeup pipe.
        self.socket = MagicMock()
        socket_api = SimpleNamespace(AF_INET=apx.socket.AF_INET, SOCK_DGRAM=apx.socket.SOCK_DGRAM,
                                     SOL_SOCKET=apx.socket.SOL_SOCKET, SO_BINDTODEVICE=25,
                                     socket=Mock(return_value=self.socket))
        patches.enter_context(patch.object(apx, 'socket', socket_api))
        patches.enter_context(patch.object(self.loop, 'sock_recv', side_effect=self.receive))
        patches.enter_context(patch.object(self.loop, 'sock_sendall', side_effect=self.send))
        patches.enter_context(patch.object(self.device, '_route', return_value={'ready': True}))
        self.addAsyncCleanup(self.device.close)

    async def receive(self, sock, length):
        self.assertIs(sock, self.socket)
        raw, processed = await self.incoming.get()
        self.loop.call_soon(processed.set_result, None)
        return raw[:length]

    async def send(self, sock, raw):
        self.assertIs(sock, self.socket)
        self.outgoing.put_nowait(codec.decode(raw))

    async def inject(self, packet):
        raw = packet if isinstance(packet, bytes) else codec.encode(packet)
        processed = self.loop.create_future()
        self.incoming.put_nowait((raw, processed))
        await asyncio.wait_for(processed, 1)

    async def next_tx(self, timeout=1):
        return await asyncio.wait_for(self.outgoing.get(), timeout)

    def packet(self, kind, sequence, correlation=0, payload=FRAME):
        return codec.Packet(kind, sequence, correlation, payload, self.device.version)

    async def negotiate(self, families=codec.Capability.DNP3, *, small_results=False):
        operation = asyncio.create_task(self.device.hello(small_results=small_results))
        hello = await self.next_tx()
        self.assertEqual(hello.kind, codec.Kind.HELLO)
        self.assertEqual(hello.version, codec.EFFICIENT_VERSION)
        await self.inject(codec.welcome(10, hello, families))
        result = await asyncio.wait_for(operation, 1)
        self.assertTrue(result['ok'])
        self.assertEqual(result['negotiated_families'], int(families))
        self.assertEqual(result['negotiated_version'], codec.EFFICIENT_VERSION)
        self.socket.bind.assert_called_once_with((LOCAL, self.device.config.port))
        self.socket.connect.assert_called_once_with((GATEWAY, self.device.config.port))

    async def test_default_backend_is_dormant(self):
        parser = argparse.ArgumentParser()
        apx.add_args(parser)
        device = apx.from_args(parser.parse_args([]))
        self.assertIsInstance(device, apx.PersistentBackend)
        self.assertEqual((await device.events(wait=0))['events'], [])
        self.assertFalse((await device.status())['unsolicited_receive_supported'])
        with self.assertRaises(ValueError):
            await device.hello()
        self.socket.bind.assert_not_called()

    async def test_reconnect_does_not_replay_previous_receive_events(self):
        await self.negotiate()
        old = self.packet(codec.Kind.DNP3, 55000)
        await self.inject(old)
        await self.next_tx()
        self.assertEqual(len((await self.device.events(wait=0))['events']), 1)
        await self.device.close()
        self.assertEqual((await self.device.events(wait=0))['events'], [])
        self.device.next_send_at = 0
        operation = asyncio.create_task(self.device.hello())
        hello = await self.next_tx()
        await self.inject(codec.welcome(11, hello, codec.Capability.DNP3))
        self.assertTrue((await operation)['ok'])
        self.assertEqual((await self.device.events(wait=0))['events'], [])
        await self.inject(old)
        self.assertEqual((await self.device.events(wait=0))['events'], [])

    async def test_receiver_demultiplexes_unsolicited_data_during_pending_request(self):
        await self.negotiate()
        self.device.next_send_at = 0
        sending = asyncio.create_task(self.device.send('dnp3', FRAME.hex()))
        request = await self.next_tx()
        received = self.packet(codec.Kind.DNP3, 10000)
        await self.inject(b'invalid envelope')
        await self.inject(codec.Packet(codec.Kind.ACK, 15, request.sequence % 0xffffffff + 1))
        await self.inject(received)
        self.assertTrue(codec.matches_ack(received, await self.next_tx()))
        self.assertFalse(sending.done())
        await self.inject(codec.ack(12, request))
        result = await asyncio.wait_for(sending, 1)
        self.assertEqual(result['status'], 'gateway_envelope_received')
        self.assertIsNone(result['delivered_to_recipient'])
        self.assertIsNone(result['read_by_recipient'])
        events = await self.device.events(after=0, wait=0)
        self.assertEqual([(x['family'], x['hex'], x['sequence']) for x in events['events']],
                         [('dnp3', FRAME.hex(), 10000)])
        self.assertEqual((await self.device.events(after=events['cursor'], wait=0))['events'], [])
        self.assertFalse(self.device.pending)

    async def test_duplicate_downlink_is_emitted_once_and_immediate_retry_gets_no_ack(self):
        await self.negotiate()
        packet = self.packet(codec.Kind.DNP3, 20000)
        monotonic = Mock(return_value=apx.time.monotonic() + 1)
        clock = SimpleNamespace(monotonic=monotonic, time=apx.time.time)
        with patch.object(apx, 'time', clock):
            await self.inject(packet)
            self.assertTrue(codec.matches_ack(packet, await self.next_tx()))
            extended = self.device.negotiated_at
            self.assertEqual(extended, monotonic.return_value)
            await self.inject(packet)
            self.assertTrue(self.outgoing.empty())
            monotonic.return_value += 4
            await self.inject(self.packet(codec.Kind.DNP3, packet.sequence, correlation=55))
            self.assertTrue(self.outgoing.empty())
            await self.inject(packet)
            self.assertTrue(codec.matches_ack(packet, await self.next_tx()))
            self.assertEqual(self.device.negotiated_at, extended)
        self.assertEqual(len((await self.device.events(wait=0))['events']), 1)

    async def test_first_matching_welcome_wins(self):
        operation = asyncio.create_task(self.device.hello())
        request = await self.next_tx()
        for seq, family in ((30, codec.Capability.DNP3), (31, codec.Capability.KELLY)):
            wire = codec.encode(codec.welcome(seq, request, family))
            self.incoming.put_nowait((wire, self.loop.create_future()))
        result = await asyncio.wait_for(operation, 1)
        self.assertEqual(result['negotiated_families'], int(codec.Capability.DNP3))
        self.assertEqual(self.device.capabilities, int(codec.Capability.DNP3))

    async def test_close_after_reply_arrives_keeps_disconnected_state(self):
        closers = []

        async def receive_then_close(sock, length):
            raw = await self.receive(sock, length)
            # Receiver will resolve the reply in the current task. Queue close
            # just ahead of the exchange task that consumes the resolved future.
            closers.append(asyncio.create_task(self.device.close()))
            return raw

        with patch.object(self.loop, 'sock_recv', side_effect=receive_then_close):
            operation = asyncio.create_task(self.device.hello())
            request = await self.next_tx()
            await self.inject(codec.welcome(800, request, codec.Capability.DNP3))
            await asyncio.wait_for(asyncio.gather(*closers), 1)
            with self.assertRaises((ValueError, OSError, asyncio.CancelledError)):
                await asyncio.wait_for(operation, 1)
        self.assertEqual(self.device.last_result, 'disconnected')
        self.assertFalse(self.device.capabilities)

    async def test_unsupported_expired_and_unentitled_downlinks_do_not_emit_or_ack(self):
        await self.negotiate()
        packet = self.packet(codec.Kind.DNP3, 30000)
        unnegotiated = self.packet(codec.Kind.SSTV, 30500, payload=DATA)
        await self.inject(unnegotiated)
        self.device.permitted = lambda: False
        await self.inject(packet)
        self.device.permitted = lambda: True
        self.device.negotiated_at -= 121
        await self.inject(packet)
        self.assertEqual((await self.device.events(wait=0))['events'], [])
        self.assertTrue(self.outgoing.empty())
        self.assertFalse((await self.device.status())['unsolicited_receive_supported'])

    async def test_longpoll_wakes_all_readers_and_close_removes_pending(self):
        await self.negotiate()
        readers = [asyncio.create_task(self.device.events(after=0, wait=5)) for _ in range(2)]
        await asyncio.sleep(0)
        self.assertFalse(any(reader.done() for reader in readers))
        packet = self.packet(codec.Kind.DNP3, 40000)
        await self.inject(packet)
        await self.next_tx()
        first, second = await asyncio.wait_for(asyncio.gather(*readers), 1)
        self.assertEqual(first, second)
        self.assertEqual(first['events'][0]['sequence'], 40000)
        pending_reader = asyncio.create_task(self.device.events(after=first['cursor'], wait=5))
        self.device.next_send_at = 0
        pending_send = asyncio.create_task(self.device.send('dnp3', FRAME.hex()))
        await self.next_tx()
        await self.device.close()
        with self.assertRaises((OSError, ValueError, asyncio.CancelledError)):
            await asyncio.wait_for(pending_send, 1)
        self.assertFalse((await asyncio.wait_for(pending_reader, 1))['connected'])
        self.assertFalse(self.device.pending)
        self.assertFalse(self.device.capabilities)
        self.assertIsNone(self.device.receiver)
        self.assertIsNone(self.device.radio)
        self.socket.close.assert_called_once()

    async def test_ring_overflow_reports_gap_and_retains_latest_128(self):
        await self.negotiate()
        for seq in range(1, 131):
            packet = self.packet(codec.Kind.DNP3, seq)
            await self.inject(packet)
            self.assertTrue(codec.matches_ack(packet, await self.next_tx()))
        result = await self.device.events(after=1, wait=0)
        self.assertEqual(result['cursor'], 130)
        self.assertTrue(result['gap'])
        self.assertEqual([e['id'] for e in result['events']], list(range(3, 131)))
        self.assertFalse((await self.device.events(after=2, wait=0))['gap'])

    async def test_delayed_first_welcome_does_not_queue_fallback_offers(self):
        operation = asyncio.create_task(self.device.hello(small_results=True))
        request = await self.next_tx()
        await asyncio.sleep(1.2)  # Longer than the ordinary per-exchange wait.
        self.assertFalse(operation.done())
        self.assertTrue(self.outgoing.empty())
        await self.inject(codec.welcome(11, request, SMALL_FAMILIES))
        result = await asyncio.wait_for(operation, 1)
        self.assertTrue(result['ok'])
        self.assertEqual(result['negotiated_version'], codec.EFFICIENT_VERSION)
        self.assertTrue(self.outgoing.empty())

    async def test_v1_fallback_pins_version_and_keeps_correlated_receipts(self):
        with patch.object(apx, 'VERSION_PROBE_TIMEOUT', 0.01):
            operation = asyncio.create_task(self.device.hello())
            probe = await self.next_tx()
            self.assertEqual(probe.version, codec.EFFICIENT_VERSION)
            request = await self.next_tx()
            self.assertEqual(request.version, codec.VERSION)
            self.assertEqual(request.sequence, probe.sequence % codec.MAX_SEQUENCE + 1)
            await self.inject(codec.welcome(11, probe, codec.Capability.SSTV | codec.Capability.WEATHER_SHORT))
            self.assertFalse(operation.done())
            await self.inject(codec.welcome(12, request, codec.Capability.SSTV))
            result = await asyncio.wait_for(operation, 1)
        self.assertEqual(result['negotiated_version'], codec.VERSION)
        self.assertEqual(result['negotiated_families'], codec.Capability.SSTV)
        with self.assertRaisesRegex(ValueError, 'version 2'):
            await self.device.send('sstv_batch', DATA.hex())
        self.assertAlmostEqual(self.device.next_send_at - self.device.last_send, apx.LEGACY_SPACING, places=3)
        self.device.next_send_at = 0
        operation = asyncio.create_task(self.device.send('sstv', DATA.hex()))
        request = await self.next_tx()
        self.assertEqual(request.version, codec.VERSION)
        self.assertFalse(operation.done())
        await self.inject(codec.ack(13, request))
        self.assertEqual((await operation)['status'], 'gateway_envelope_received')

    async def test_default_hello_omits_small_results_for_existing_browsers(self):
        operation = asyncio.create_task(self.device.hello())
        request = await self.next_tx()
        welcome = codec.welcome(10, request, DICTIONARY_FAMILIES)
        self.assertEqual(codec.negotiated(request, welcome), SMALL_FAMILIES & ~codec.Capability.SMALL_RESULT)
        await self.inject(welcome)
        self.assertEqual((await operation)['negotiated_families'], int(SMALL_FAMILIES & ~codec.Capability.SMALL_RESULT))

    async def test_opt_in_falls_back_to_existing_v2_gateway(self):
        with patch.object(apx, 'VERSION_PROBE_TIMEOUT', 0.25):
            operation = asyncio.create_task(self.device.hello(small_results=True))
            feature_probe = await self.next_tx()
            without_feature = await self.next_tx()
            self.assertEqual(without_feature.sequence, feature_probe.sequence % codec.MAX_SEQUENCE + 1)
            self.assertEqual(without_feature.version, codec.EFFICIENT_VERSION)
            self.assertNotEqual(without_feature.payload, feature_probe.payload)
            await self.inject(codec.welcome(11, feature_probe, SMALL_FAMILIES))
            self.assertFalse(operation.done())
            await self.inject(codec.welcome(12, without_feature, SMALL_FAMILIES))
            result = await operation
        self.assertEqual(result['negotiated_version'], codec.EFFICIENT_VERSION)
        self.assertEqual(result['negotiated_families'], int(SMALL_FAMILIES & ~codec.Capability.SMALL_RESULT))
        self.assertTrue(self.outgoing.empty())

    async def test_small_result_can_beat_send_return_and_is_enqueued_before_ack(self):
        await self.negotiate(SMALL_FAMILIES, small_results=True)
        self.device.next_send_at = 0
        return_from_send = asyncio.Event()

        async def send(sock, raw):
            packet = codec.decode(raw)
            if packet.kind == codec.Kind.ACK:
                events = (await self.device.events(wait=0))['events']
                self.assertEqual([item['family'] for item in events], ['small_result'])
            await self.send(sock, raw)
            if packet.kind == codec.Kind.SSTV_BATCH:
                await return_from_send.wait()

        with patch.object(self.loop, 'sock_sendall', side_effect=send):
            operation = asyncio.create_task(self.device.send('sstv_batch', WEATHER_SHORT.hex()))
            request = await self.next_tx()
            data = weather_result()
            result = self.packet(codec.Kind.SMALL_RESULT, 20000, request.sequence, data)
            try:
                await self.inject(result)
                self.assertTrue(codec.matches_ack(result, await self.next_tx()))
                self.assertFalse(operation.done())
                events = (await self.device.events(wait=0))['events']
                self.assertEqual([{key: value for key, value in event.items() if key != 'received_at_ms'} for event in events],
                                 [{'id': 1, 'family': 'small_result', 'sequence': 20000, 'correlation': request.sequence,
                                   'xid': 12, 'hex': data.hex(), 'wire_bytes': len(data), 'packing': 1}])
            finally:
                return_from_send.set()
                send_result = await operation
        self.assertEqual(send_result['status'], 'datagram_sent')
        self.assertIsNone(send_result['delivered_to_recipient'])

    async def test_dictionary_result_emits_exact_standard_kf_and_rf_byte_count(self):
        await self.negotiate(DICTIONARY_FAMILIES, small_results=True)
        self.device.next_send_at = 0
        await self.device.send('sstv_batch', WEATHER_SHORT.hex())
        request = await self.next_tx()
        wire, standard, body = dictionary_weather()
        monotonic = Mock(return_value=apx.time.monotonic() + 1)
        clock = SimpleNamespace(monotonic=monotonic, time=apx.time.time)
        packet = self.packet(codec.Kind.SMALL_RESULT, 40000, request.sequence, wire)
        with patch.object(apx, 'time', clock):
            raw = codec.encode(packet)
            crc_byte = 16 + 12
            await self.inject(raw[:crc_byte] + bytes([raw[crc_byte] ^ 1]) + raw[crc_byte + 1:])
            self.assertTrue(self.outgoing.empty())
            self.assertEqual((await self.device.events(wait=0))['events'], [])
            await self.inject(packet)
            self.assertTrue(codec.matches_ack(packet, await self.next_tx()))
            monotonic.return_value += 4
            await self.inject(replace(packet, payload=standard))
            self.assertTrue(self.outgoing.empty())
            await self.inject(packet)
            self.assertTrue(codec.matches_ack(packet, await self.next_tx()))
        item, = (await self.device.events(wait=0))['events']
        data = bytes.fromhex(item['hex'])
        self.assertEqual(data, standard)
        self.assertEqual(zlib.decompress(data[16:]), body)
        self.assertEqual(item['wire_bytes'], len(wire))
        self.assertEqual(item['packing'], 2)
        self.assertEqual(item['correlation'], request.sequence)

    async def test_dictionary_result_requires_its_own_negotiated_capability(self):
        await self.negotiate(SMALL_FAMILIES, small_results=True)
        self.device.next_send_at = 0
        await self.device.send('sstv_batch', WEATHER_SHORT.hex())
        request = await self.next_tx()
        wire, standard, _ = dictionary_weather()
        packet = self.packet(codec.Kind.SMALL_RESULT, 40001, request.sequence, wire)
        await self.inject(packet)
        self.assertTrue(self.outgoing.empty())
        self.assertEqual((await self.device.events(wait=0))['events'], [])
        await self.inject(replace(packet, payload=standard))
        self.assertTrue(codec.matches_ack(packet, await self.next_tx()))
        self.assertEqual(len((await self.device.events(wait=0))['events']), 1)

    async def test_dictionary_result_over_browser_limit_after_normalisation_is_not_accepted(self):
        await self.negotiate(DICTIONARY_FAMILIES, small_results=True)
        self.device.next_send_at = 0
        await self.device.send('sstv_batch', WEATHER_SHORT.hex())
        request = await self.next_tx()
        wire, standard, _ = dictionary_weather(note_size=275)
        self.assertLessEqual(len(wire), codec.MAX_SMALL_RESULT_PAYLOAD)
        self.assertGreater(len(standard), codec.MAX_SMALL_RESULT_PAYLOAD)
        await self.inject(self.packet(codec.Kind.SMALL_RESULT, 40002, request.sequence, wire))
        self.assertTrue(self.outgoing.empty())
        self.assertEqual((await self.device.events(wait=0))['events'], [])

    async def test_invalid_unknown_expired_and_other_epoch_results_do_not_emit_or_ack(self):
        await self.negotiate(SMALL_FAMILIES, small_results=True)
        for payload in (bytes.fromhex('a553060c0a020512d6888303d8b0'),  # wrong source
                        bytes.fromhex('a553060c0a020512d6878304aab2'),  # wrong op
                        bytes.fromhex('a553060c0a020712d68783035b5d236e'),  # non-object args
                        WEATHER_SHORT + DATA):  # ambiguous multi-frame request
            self.device.next_send_at = 0
            self.assertTrue((await self.device.send('sstv_batch', payload.hex()))['ok'])
            request = await self.next_tx()
            await self.inject(self.packet(codec.Kind.SMALL_RESULT, 30, request.sequence, weather_result()))
        self.assertFalse(self.device.small_requests)
        self.assertTrue(self.outgoing.empty())

        self.device.next_send_at = 0
        await self.device.send('sstv_batch', WEATHER_SHORT.hex())
        request = await self.next_tx()
        result = self.packet(codec.Kind.SMALL_RESULT, 31, request.sequence, weather_result())
        raw = codec.encode(result)
        await self.inject(raw[:-1] + bytes([raw[-1] ^ 1]))  # corrupt zlib trailer
        bad_crc = 16 + 12
        await self.inject(raw[:bad_crc] + bytes([raw[bad_crc] ^ 1]) + raw[bad_crc + 1:])
        await self.inject(replace(result, correlation=request.sequence % codec.MAX_SEQUENCE + 1))
        self.device.small_requests[request.sequence].expires = apx.time.monotonic() - 1
        await self.inject(result)
        self.assertTrue(self.outgoing.empty())
        self.assertEqual((await self.device.events(wait=0))['events'], [])

        self.device.next_send_at = 0
        await self.device.send('sstv_batch', WEATHER_SHORT.hex())
        next_request = await self.next_tx()
        self.assertIn(next_request.sequence, self.device.small_requests)
        self.device.next_send_at = 0
        reconnect = asyncio.create_task(self.device.hello(small_results=True))
        hello = await self.next_tx()
        await self.inject(codec.welcome(13, hello, SMALL_FAMILIES))
        self.assertTrue((await reconnect)['ok'])
        await self.inject(replace(result, correlation=next_request.sequence))
        self.assertTrue(self.outgoing.empty())
        self.assertEqual((await self.device.events(wait=0))['events'], [])

    async def test_short_retries_pin_new_sequences_and_deliver_one_result(self):
        await self.negotiate(SMALL_FAMILIES, small_results=True)
        monotonic = Mock(return_value=apx.time.monotonic() + 1)
        clock = SimpleNamespace(monotonic=monotonic, time=apx.time.time)
        with patch.object(apx, 'time', clock), patch.object(apx, 'MAX_SMALL_REQUEST_SEQUENCES', 2):
            sequences = []
            for _ in range(2):
                self.device.next_send_at = 0
                await self.device.send('sstv_batch', WEATHER_SHORT.hex())
                sequences.append((await self.next_tx()).sequence)
            first, retry = sequences
            self.assertNotEqual(first, retry)
            self.assertIs(self.device.small_requests[first], self.device.small_requests[retry])
            self.device.next_send_at = 0
            with self.assertRaisesRegex(ValueError, 'correlation is unavailable'):
                await self.device.send('sstv_batch', WEATHER_SHORT.hex())
            self.assertTrue(self.outgoing.empty())

            result = self.packet(codec.Kind.SMALL_RESULT, 20000, first, weather_result())
            await self.inject(result)
            self.assertTrue(codec.matches_ack(result, await self.next_tx()))
            await self.inject(result)
            self.assertTrue(self.outgoing.empty())
            monotonic.return_value += 4
            await self.inject(result)
            self.assertTrue(codec.matches_ack(result, await self.next_tx()))
            alias_result = replace(result, sequence=20001, correlation=retry)
            await self.inject(alias_result)
            self.assertTrue(codec.matches_ack(alias_result, await self.next_tx()))
            await self.inject(replace(alias_result, sequence=20002, payload=weather_result(b'{"app":"wx","error":"conflict"}')))
            self.assertTrue(self.outgoing.empty())
        self.assertEqual(len((await self.device.events(wait=0))['events']), 1)

    async def test_new_weather_request_can_reuse_a_completed_xid(self):
        await self.negotiate(SMALL_FAMILIES, small_results=True)
        requests = []
        for sequence, place in ((30001, 'First'), (30002, 'Second')):
            self.device.next_send_at = 0
            await self.device.send('sstv_batch', WEATHER_SHORT.hex())
            request = await self.next_tx()
            requests.append(request)
            data = weather_result(json.dumps({'app': 'wx', 'place': place}).encode())
            result = self.packet(codec.Kind.SMALL_RESULT, sequence, request.sequence, data)
            await self.inject(result)
            self.assertTrue(codec.matches_ack(result, await self.next_tx()))
        events = (await self.device.events(wait=0))['events']
        self.assertEqual([item['xid'] for item in events], [12, 12])
        self.assertEqual([item['correlation'] for item in events], [request.sequence for request in requests])
        self.assertEqual([codec.validate_small_result(bytes.fromhex(item['hex']))['place'] for item in events], ['First', 'Second'])

    async def test_v2_batches_are_paced_and_have_no_envelope_receipt(self):
        await self.negotiate(codec.Capability.SSTV | codec.Capability.WEATHER_SHORT)
        payload = codec.pack_sstv_batch([DATA, DATA])
        send = asyncio.create_task(self.device.send('sstv_batch', payload.hex()))
        await asyncio.sleep(0)
        self.assertTrue(self.outgoing.empty())
        request = await self.next_tx()
        self.assertEqual(request.kind, codec.Kind.SSTV_BATCH)
        self.assertEqual(request.payload, payload)
        result = await asyncio.wait_for(send, 1)
        self.assertEqual(result['status'], 'datagram_sent')
        self.assertIsNone(result['reply_kind'])
        self.assertIsNone(result['delivered_to_recipient'])
        self.assertFalse(self.device.pending)

        wrong_version = codec.Packet(codec.Kind.SSTV, 830, payload=DATA)
        downlink = self.packet(codec.Kind.SSTV_BATCH, 830, payload=payload)
        await self.inject(wrong_version)
        await self.inject(downlink)
        await self.inject(downlink)
        self.assertTrue(self.outgoing.empty())
        events = (await self.device.events(wait=0))['events']
        self.assertEqual([(e['family'], e['hex']) for e in events], [('sstv', payload.hex())])
        with self.assertRaises(ValueError):
            await self.device.send('sstv_batch', (DATA * (codec.DEFAULT_BATCH_PAYLOAD // len(DATA) + 1)).hex())

    async def test_overlapping_requests_wait_for_admission_instead_of_http_conflict(self):
        admitted=asyncio.Event()
        async def second():
            async with self.device._admit(): admitted.set()
        async with self.device._admit():
            task=asyncio.create_task(second())
            for _ in range(3): await asyncio.sleep(0)
            self.assertFalse(admitted.is_set())
            self.assertEqual(self.device.admission_waiters,1)
        await asyncio.wait_for(task,1)
        self.assertTrue(admitted.is_set())
        self.assertEqual(self.device.admission_waiters,0)
        self.assertFalse(self.device.lock.locked())

    async def test_admission_wait_is_bounded_and_does_not_release_active_sender(self):
        self.device.config=replace(self.device.config,timeout=1)
        async with self.device._admit():
            with self.assertRaises(apx.BusyError):
                async with self.device._admit(): self.fail('Concurrent sender admitted')
            self.assertTrue(self.device.lock.locked())
            self.assertEqual(self.device.admission_waiters,0)

    async def test_disconnected_queued_request_never_sends_on_a_new_connection(self):
        async def second():
            async with self.device._admit(): self.fail('Stale request admitted')
        async with self.device._admit():
            task=asyncio.create_task(second())
            for _ in range(3): await asyncio.sleep(0)
            await self.device.close()
        with self.assertRaisesRegex(ValueError,'connection changed'):
            await task
        self.assertFalse(self.device.lock.locked())

    async def test_start_receipt_after_three_seconds_does_not_trigger_duplicate_radio_send(self):
        self.device.config=replace(self.device.config,timeout=12)
        await self.negotiate(codec.Capability.SSTV)
        self.device.next_send_at=0
        task=asyncio.create_task(self.device.send('sstv',START.hex()))
        request=await self.next_tx()
        await asyncio.sleep(3.2)
        self.assertTrue(self.outgoing.empty())
        self.assertFalse(task.done())
        await self.inject(codec.ack(999,request))
        self.assertTrue((await asyncio.wait_for(task,1))['ok'])

    async def test_v2_start_retry_keeps_the_same_sequence_and_bounds_failure(self):
        await self.negotiate(codec.Capability.SSTV)
        self.device.next_send_at = 0
        send = asyncio.create_task(self.device.send('sstv', START.hex()))
        first = await self.next_tx()
        retry = await self.next_tx(timeout=2)
        self.assertEqual(first, retry)
        self.assertTrue(codec.requires_ack(first))
        result = await asyncio.wait_for(send, 2)
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'no_correlated_reply')
        self.assertIsNone(result['delivered_to_recipient'])
        self.assertFalse(self.device.pending)
        self.assertFalse(self.device.capabilities)

    async def test_v2_start_receipt_window_covers_the_confirmed_radio_round_trip(self):
        await self.negotiate(codec.Capability.SSTV)
        self.device.config = replace(self.device.config, timeout=apx.Config().timeout)
        self.device.next_send_at = 0
        wait_for = asyncio.wait_for
        receipt_timeouts = []

        async def lose_first_receipt(awaitable, timeout):
            if any(future is awaitable for _, future in self.device.pending.values()):
                receipt_timeouts.append(timeout)
                if len(receipt_timeouts) == 1:
                    raise asyncio.TimeoutError
            return await wait_for(awaitable, timeout)

        with patch.object(apx.asyncio, 'wait_for', side_effect=lose_first_receipt):
            send = asyncio.create_task(self.device.send('sstv', START.hex()))
            first = await self.next_tx()
            retry = await self.next_tx(timeout=2)
            self.assertEqual(first, retry)
            await self.inject(codec.ack(17, retry))
            self.assertEqual((await asyncio.wait_for(send, 1))['status'], 'gateway_envelope_received')
        self.assertEqual(receipt_timeouts, [6.0, 12.0])

    async def test_disconnect_during_route_check_prevents_open_and_transmit(self):
        entered, release = threading.Event(), threading.Event()

        def route():
            entered.set()
            if not release.wait(2):
                raise RuntimeError('test timed out waiting for disconnect')
            return {'ready': True}

        with patch.object(self.device, '_route', side_effect=route):
            operation = asyncio.create_task(self.device.hello())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                await self.device.close()
            finally:
                release.set()
            try:
                await asyncio.wait_for(operation, 2)
            except (OSError, ValueError, asyncio.CancelledError):
                pass
        self.socket.bind.assert_not_called()
        self.assertTrue(self.outgoing.empty())
        self.assertIsNone(self.device.radio)


class HttpTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, method, path, *, allowed=True, token='unit-test', body=b'{}'):
        backend = SimpleNamespace(events=AsyncMock(return_value={'events': [], 'cursor': 0}),
                                  close=AsyncMock(), last_send=apx.time.monotonic(),
                                  hello=AsyncMock(side_effect=apx.BusyError('busy')))
        hub = SimpleNamespace(args=SimpleNamespace(token='unit-test'), apx=backend,
                              apx_transmit_allowed=Mock(return_value=allowed))
        reader = asyncio.StreamReader()
        reader.feed_data((f'{method} /api/apx/{path} HTTP/1.1\r\nHost: localhost:8025\r\n'
                          f'X-Kelly-Apx: 1\r\nX-Kelly-Token: {token}\r\nContent-Length: {len(body)}\r\n\r\n').encode() + body)
        reader.feed_eof()
        writer = MagicMock()
        writer.get_extra_info.side_effect = lambda key: ('127.0.0.1', 12345) if key == 'peername' else None
        writer.drain = AsyncMock()
        await bridge.handle(reader, writer, hub)
        raw = b''.join(call.args[0] for call in writer.write.call_args_list)
        head, encoded = raw.split(b'\r\n\r\n', 1)
        return int(head.split()[1]), json.loads(encoded), backend

    async def test_events_disconnect_and_busy_http_contract(self):
        status, _, backend = await self.request('GET', 'events?after=7&wait=0')
        self.assertEqual(status, 200)
        backend.events.assert_awaited_once_with(7, 0)
        for opts in ({'allowed': False}, {'token': 'wrong'}):
            status, _, backend = await self.request('GET', 'events?after=7&wait=0', **opts)
            self.assertEqual(status, 403)
            backend.events.assert_not_awaited()
        status, _, backend = await self.request('GET', 'events?after=bad')
        self.assertEqual(status, 400)
        backend.events.assert_not_awaited()
        status, _, backend = await self.request('POST', 'disconnect', allowed=False)
        self.assertEqual(status, 200)
        backend.close.assert_awaited_once()
        status, _, backend = await self.request('POST', 'disconnect', token='wrong')
        self.assertEqual(status, 403)
        backend.close.assert_not_awaited()
        status, result, _ = await self.request('POST', 'hello')
        self.assertEqual(status, 409)
        self.assertGreater(result['retry_after_ms'], 0)

    async def test_hello_small_result_opt_in_is_explicit_and_boolean(self):
        status, _, backend = await self.request('POST', 'hello', body=b'{"small_results":true}')
        self.assertEqual(status, 409)
        backend.hello.assert_awaited_once_with(small_results=True)
        status, _, backend = await self.request('POST', 'hello')
        self.assertEqual(status, 409)
        backend.hello.assert_awaited_once_with()
        for body in (b'{"small_results":1}', b'{"small_results":null}', b'{"small_results":true,"extra":0}'):
            status, _, backend = await self.request('POST', 'hello', body=body)
            self.assertEqual(status, 400)
            backend.hello.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
