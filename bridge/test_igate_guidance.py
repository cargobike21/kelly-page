"""Regression tests for the aprsc iGate developer guidance; no real APRS traffic."""
import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

TEMP = tempfile.TemporaryDirectory()
os.environ['KELLY_IGATE_PRIVACY_FILE'] = TEMP.name + '/privacy.json'
os.environ['KELLY_IGATE_RX_FILE'] = TEMP.name + '/rx.jsonl'
import kelly_igate as ki
import kelly_bridge as bridge
import meshprs

CALL = 'VK4XXX-10'
BEACON = dict(call=CALL, lat=-27.5, lon=153.0)

class GuidanceTests(unittest.IsolatedAsyncioTestCase):
    def gate(self):
        gate = ki.Igate()
        gate.cfg = dict(on=True, call=CALL, dry=False)
        gate.writer = Mock()
        gate.writer.drain = AsyncMock()
        gate.verified = True
        return gate

    def test_registered_identifier_is_shared(self):
        self.assertEqual(ki.TOCALL, 'APKPGI')
        self.assertEqual(meshprs.TOCALL, ki.TOCALL)
        self.assertEqual(bridge.APRS_TOCALL, ki.TOCALL)

    async def test_own_beacon_reuses_existing_verified_connection(self):
        gate = self.gate()
        with patch.object(bridge.asyncio, 'open_connection', new_callable=AsyncMock) as connect:
            result = await bridge.aprs_beacon(BEACON, gate)
        connect.assert_not_called()
        self.assertTrue(result['sent'])
        self.assertIn(b'>APKPGI,TCPIP*:', gate.writer.write.call_args.args[0])

    async def test_beacon_different_login_never_opens_second_connection(self):
        gate = self.gate()
        with patch.object(bridge.asyncio, 'open_connection', new_callable=AsyncMock) as connect:
            result = await bridge.aprs_beacon(dict(BEACON, call='VK4ZZZ-10'), gate)
        connect.assert_not_called()
        self.assertFalse(result['ok'])
        gate.writer.write.assert_not_called()

    async def test_unverified_igate_never_falls_back_to_another_beacon_socket(self):
        gate = self.gate(); gate.verified = False
        with patch.object(bridge.asyncio, 'open_connection', new_callable=AsyncMock) as connect:
            result = await bridge.aprs_beacon(BEACON, gate)
        connect.assert_not_called()
        self.assertFalse(result['sent'])

    async def test_one_shot_ownership_blocks_second_beacon_and_igate_start(self):
        gate = self.gate(); gate.cfg = dict(on=False); gate.beacon_active = True
        with patch.object(bridge.asyncio, 'open_connection', new_callable=AsyncMock) as connect:
            result = await bridge.aprs_beacon(BEACON, gate)
            self.assertFalse(gate.configure(dict(on=True, call=CALL))['ok'])
        connect.assert_not_called(); self.assertFalse(result['ok'])

    async def test_dry_beacon_never_connects(self):
        gate = self.gate()
        with patch.object(bridge.asyncio, 'open_connection', new_callable=AsyncMock) as connect:
            result = await bridge.aprs_beacon(dict(BEACON, dry=True), gate)
        connect.assert_not_called(); gate.writer.write.assert_not_called()
        self.assertTrue(result['dry']); self.assertFalse(result['sent'])

    def test_disconnect_discards_held_fixes_before_reconnect(self):
        gate = self.gate()
        gate.waiting = {'VK4XXX-9': [dict(x=dict(src='VK4XXX-9',lat=-27.5,lon=153.0), line='old', t=time.time(), raw=None)]}
        old_writer = gate.writer
        gate._close()
        self.assertFalse(gate.waiting); self.assertFalse(gate.verified)
        old_writer.close.assert_called_once()
        gate.writer = Mock(); gate.verified = True
        gate.flush_due(time.time()+1000)
        gate.writer.write.assert_not_called()

    def test_offline_fixes_are_not_held_for_later(self):
        gate = self.gate(); gate.verified = False
        result = gate._wait('VK4XXX-9',time.time(),'old',None,{},1)
        self.assertFalse(result['ok']); self.assertFalse(gate.waiting)

    def test_pre_connection_browser_observations_are_dropped(self):
        gate = self.gate(); gate.since = time.time()
        for packet in [dict(src='VK4XXX-9',lat=-27.5,lon=153.0), dict(src='VK4XXX-9',body='T#001'), dict(mprs='00')]:
            result = gate._one(dict(packet, rxAt=(gate.since-1)*1000))
            self.assertEqual(result['reason'], 'late')
        gate.writer.write.assert_not_called()

    def test_generated_packet_trailing_spaces_are_not_trimmed_at_write(self):
        gate = self.gate()
        line = 'VK4XXX-9>APKPGI,qAO,VK4XXX-10:>two trailing spaces  '
        gate._write(line)
        self.assertEqual(gate.writer.write.call_args.args[0], line.encode('ascii')+b'\r\n')

    def test_unexpected_non_ascii_generated_line_is_not_silently_replaced(self):
        gate = self.gate()
        with self.assertRaises(UnicodeEncodeError):
            gate._write('VK4XXX>APKPGI:>unexpected \xff')
        gate.writer.write.assert_not_called()

    def test_failed_socket_write_invalidates_the_connection(self):
        gate = self.gate(); writer = gate.writer
        writer.write.side_effect = ConnectionError('disconnected')
        result = gate._out('VK4XXX>APKPGI:>test')
        self.assertFalse(result['ok']); self.assertFalse(gate.verified)
        self.assertIsNone(gate.writer); writer.close.assert_called_once()

    async def test_dns_hostname_is_used_again_on_every_connection(self):
        gate = ki.Igate(); gate.cfg = dict(on=True, call=CALL, server='rotate.aprs2.net', port=14580,
                                           filter='', status='', statusMin=30, vers='test', **{'pass':'1'})
        async def open_fake(*args, **kwargs):
            reader = Mock(); reader.readline = AsyncMock(side_effect=[b'# fake\r\n', b'# logresp VK4XXX-10 verified, server TEST\r\n', b''])
            writer = Mock(); writer.drain = AsyncMock(); writer.get_extra_info.return_value = ('192.0.2.1',14580)
            return reader, writer
        with patch.object(ki.asyncio, 'open_connection', side_effect=open_fake) as connect:
            for _ in range(2):
                with self.assertRaises(ConnectionError): await gate._session()
                gate._close()
        self.assertEqual([c.args[:2] for c in connect.call_args_list], [('rotate.aprs2.net',14580)]*2)

if __name__ == '__main__':
    try: unittest.main()
    finally: TEMP.cleanup()
