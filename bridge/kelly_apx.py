"""Opt-in APX USB packet backend for negotiated application datagrams.

This experimental request/reply boundary is separate from the Tait transport.
Codec negotiation is not evidence of native TMS or a completed file transfer.
"""
from __future__ import annotations

import asyncio
from collections import deque
import contextlib
import hmac
import ipaddress
import json
import math
from pathlib import Path
import re
import secrets
import socket
import subprocess
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import apx_usb_probe
import apx_data


SESSION_SECONDS = 120
LEGACY_SPACING = 3.0
VERSION_PROBE_TIMEOUT = 60.0
START_RECEIPT_TIMEOUT = 6.0
SMALL_REQUEST_SECONDS = 90  # Four 20-second browser SHORT attempts and send pacing.
MAX_SMALL_REQUEST_SEQUENCES = 128
FAMILIES = {'kelly': (apx_data.Kind.KELLY, apx_data.Capability.KELLY),
            'sstv': (apx_data.Kind.SSTV, apx_data.Capability.SSTV),
            'dnp3': (apx_data.Kind.DNP3, apx_data.Capability.DNP3),
            'sstv_batch': (apx_data.Kind.SSTV_BATCH, apx_data.Capability.SSTV)}
CODEC_FAMILIES = apx_data.Capability.KELLY | apx_data.Capability.SSTV | apx_data.Capability.DNP3


@dataclass(frozen=True)
class Config:
    interface: str = ''
    local_ip: str = ''
    gateway: str = ''
    port: int = 47025
    transmit: bool = False
    timeout: float = 12.0
    radio_id: int = 0
    # Bluetooth PAN instead of the USB lead: the radio's BT address. The interface (bnep0) must be
    # the one BlueZ reports for this radio's connected NAP link (verified 2026-12-06 on a bench Pi).
    bt_address: str = ''

    def __post_init__(self):
        if self.interface and (len(self.interface) > 15 or not all(c.isalnum() or c in '_.-' for c in self.interface)):
            raise ValueError('Invalid APX USB interface name')
        if self.bt_address and not re.fullmatch(r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}', self.bt_address):
            raise ValueError('Invalid APX Bluetooth address')
        if self.local_ip:
            local = ipaddress.IPv4Address(self.local_ip)
            if local.is_multicast or local.is_unspecified or local.is_loopback or int(local) >= 0xe0000000:
                raise ValueError('APX source must be a unicast IPv4 address')
        if self.gateway:
            target = ipaddress.IPv4Address(self.gateway)
            if target.is_multicast or target.is_unspecified or target.is_loopback or int(target) >= 0xe0000000:
                raise ValueError('APX gateway must be a unicast IPv4 address')
        if not 1024 <= self.port <= 65535 or not 1 <= self.timeout <= 30:
            raise ValueError('Invalid APX port or timeout')
        if type(self.radio_id) is not int or not 0 <= self.radio_id < 0xffffff:
            raise ValueError('Invalid operator-configured APX radio ID')
        if self.transmit and (not self.interface or not self.local_ip or not self.gateway):
            raise ValueError('APX transmit needs an explicit USB interface, source address and gateway')


class Backend:
    def __init__(self, config: Config):
        self.config = config
        self.lock = asyncio.Lock()
        self.last_send = -1e9
        self.capabilities = 0
        self.version = apx_data.VERSION
        self.negotiated_at = 0.0
        self.last_result = 'not_tested'

    def _clear_negotiation(self):
        self.capabilities = 0
        self.version = apx_data.VERSION
        self.negotiated_at = 0.0

    def _accept_welcome(self, request, reply):
        self.capabilities = int(apx_data.negotiated(request, reply))
        self.version = reply.version
        self.negotiated_at = time.monotonic()

    def _session_current(self):
        return bool(self.negotiated_at and time.monotonic() - self.negotiated_at < SESSION_SECONDS)

    def _require_current_session(self):
        if self._session_current():
            return
        if self.negotiated_at:
            raise SessionExpiredError('APX session expired before transmission')
        raise ValueError('Negotiate this frame family with the gateway before sending')

    def _route(self) -> dict:
        c = self.config
        if not c.interface or not c.local_ip or not c.gateway:
            return {'ready': False, 'reason': 'APX interface, source address and gateway are not configured'}
        if c.bt_address:
            if not self._bluetooth_identity():
                return {'ready': False, 'reason': 'Selected interface is not the connected Bluetooth PAN of the configured APX'}
        else:
            interfaces = apx_usb_probe.interface_inventory(Path('/sys'))
            radio = next((i for i in interfaces if i['interface'] == c.interface), None)
            if (not radio or radio['driver'] != 'rndis_host' or
                    (radio['usb'].get('vendor_id'), radio['usb'].get('product_id')) != ('0cad', '1034')):
                return {'ready': False, 'reason': 'Selected interface is not the APX USB identity verified for this bench (0cad:1034)'}
        try:
            def query(argv):
                return json.loads(subprocess.check_output(argv, text=True, timeout=3, stderr=subprocess.DEVNULL))
            addresses = query(['ip', '-j', 'address', 'show', 'dev', c.interface])
            if not any(a.get('local') == c.local_ip for i in addresses for a in i.get('addr_info', [])):
                return {'ready': False, 'reason': 'Configured source address is not assigned to the APX interface'}
            routes = query(['ip', '-j', 'route', 'get', c.gateway, 'from', c.local_ip])
            if not routes or routes[0].get('dev') != c.interface:
                return {'ready': False, 'reason': 'Gateway route does not select the APX USB interface'}
            match = query(['ip', '-j', 'route', 'get', 'fibmatch', c.gateway, 'from', c.local_ip])
            if not match or match[0].get('dst') not in (c.gateway, c.gateway + '/32') or match[0].get('dev') != c.interface:
                return {'ready': False, 'reason': 'Configure an explicit gateway host route through the APX USB interface'}
            defaults = query(['ip', '-j', '-4', 'route', 'show', 'table', 'all', 'default'])
            if any(r.get('dev') == c.interface for r in defaults):
                return {'ready': False, 'reason': 'Remove the APX default route before transmitting'}
            kind = 'Bluetooth PAN' if c.bt_address else 'USB'
            return {'ready': True, 'reason': f'{kind} identity, source address and narrow route checks passed'}
        except (OSError, ValueError, subprocess.SubprocessError):
            return {'ready': False, 'reason': 'Could not verify the APX USB addresses and routes'}

    def _bluetooth_identity(self) -> bool:
        """BlueZ Network1 on the radio's device object: connected, NAP role, and on our interface."""
        path = '/org/bluez/hci0/dev_' + self.config.bt_address.upper().replace(':', '_')
        values = {}
        try:
            for prop in ('Connected', 'Interface', 'UUID'):
                out = subprocess.check_output(['busctl', '--json=short', 'get-property', 'org.bluez', path,
                                               'org.bluez.Network1', prop], text=True, timeout=3,
                                              stderr=subprocess.DEVNULL)
                values[prop] = json.loads(out).get('data')
        except (OSError, ValueError, subprocess.SubprocessError):
            return False
        return (values.get('Connected') is True and values.get('Interface') == self.config.interface and
                str(values.get('UUID', '')).lower() == '00001116-0000-1000-8000-00805f9b34fb')

    async def status(self) -> dict:
        route = await asyncio.to_thread(self._route)
        return {'experimental': True, 'enabled': bool(self.config.interface),
                'interface': self.config.interface, 'local_ip': self.config.local_ip,
                'gateway': self.config.gateway, 'port': self.config.port,
                'radio_id': self.config.radio_id or None, 'radio_id_source': 'operator_configured',
                'transmit_enabled': self.config.transmit, 'route': route,
                'negotiated_families': self.capabilities if self._session_current() else 0,
                'negotiated_version': self.version if self._session_current() else None,
                'last_result': self.last_result, 'native_tms_verified': False,
                'unsolicited_receive_supported': False, 'full_kelly_support': False}

    async def exchange(self, packet) -> dict:
        try:
            return await self._exchange(packet)
        except (OSError, RuntimeError, asyncio.CancelledError):
            self._clear_negotiation()
            self.last_result = 'transport_error'
            raise

    async def _exchange(self, packet) -> dict:
        if not self.config.transmit:
            raise ValueError('APX transmission is disabled; the bridge must be explicitly started with --apx-enable-tx')
        if self.lock.locked():
            raise ValueError('An APX exchange is already in progress')
        async with self.lock:
            if time.monotonic() - self.last_send < 3:
                raise ValueError('Wait at least three seconds between APX bench requests')
            raw = apx_data.encode(packet)  # Invalid user frames do not alter a working session.
            if packet.kind == apx_data.Kind.HELLO:
                self._clear_negotiation()
            route = await asyncio.to_thread(self._route)
            if not route['ready']:
                self._clear_negotiation()
                self.last_result = 'route_verification_failed'
                raise ValueError(route['reason'])
            c = self.config
            loop = asyncio.get_running_loop()
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as radio:
                # Fail closed if binding is unsupported or permission is missing.
                radio.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, (c.interface + '\0').encode())
                radio.bind((c.local_ip, c.port))
                radio.connect((c.gateway, c.port))
                radio.setblocking(False)
                await loop.sock_sendall(radio, raw)
                self.last_send = time.monotonic()
                self.last_result = 'sent_waiting_for_correlated_reply'
                deadline = loop.time() + c.timeout
                while loop.time() < deadline:
                    try:
                        answer = await asyncio.wait_for(loop.sock_recv(radio, apx_data.MAX_DATAGRAM + 1), deadline - loop.time())
                    except asyncio.TimeoutError:
                        break
                    try:
                        reply = apx_data.decode(answer)
                    except ValueError:
                        continue
                    if reply.correlation != packet.sequence:
                        continue
                    if packet.kind == apx_data.Kind.HELLO:
                        try:
                            self._accept_welcome(packet, reply)
                        except ValueError:
                            continue
                        self.last_result = 'gateway_codec_negotiated'
                    elif apx_data.matches_ack(packet, reply):
                        self.last_result = 'gateway_envelope_received'
                    else:
                        continue
                    return {'ok': True, 'status': self.last_result, 'sequence': packet.sequence,
                            'reply_kind': int(reply.kind), 'negotiated_families': self.capabilities,
                            'negotiated_version': self.version,
                            'elapsed_ms': round((time.monotonic() - self.last_send) * 1000),
                            'delivered_to_recipient': None, 'read_by_recipient': None}
            self.last_result = 'no_correlated_reply'
            self._clear_negotiation()
            return {'ok': False, 'status': self.last_result, 'sequence': packet.sequence,
                    'delivered_to_recipient': None}

    async def hello(self) -> dict:
        # Negotiate codec families, never native TMS or remote radio control.
        return await self.exchange(apx_data.hello(secrets.randbelow(0xffffffff) + 1, CODEC_FAMILIES))

    async def send(self, family: str, hex_frame: str) -> dict:
        if not isinstance(family, str) or family not in FAMILIES:
            raise ValueError('Choose a known frame family')
        kind, capability = FAMILIES[family]
        batch = kind == apx_data.Kind.SSTV_BATCH
        limit = apx_data.DEFAULT_BATCH_PAYLOAD if batch else apx_data.MAX_PAYLOAD
        if not isinstance(hex_frame, str) or len(hex_frame) > 2 * limit:
            raise ValueError(f'Frame must contain at most {limit} hex-encoded bytes')
        self._require_current_session()
        if not self.capabilities & int(capability):
            raise ValueError('Negotiate this frame family with the gateway before sending')
        if batch and self.version != apx_data.EFFICIENT_VERSION:
            raise ValueError('Negotiate version 2 with the gateway before sending a batch')
        try:
            payload = bytes.fromhex(hex_frame)
        except ValueError as error:
            raise ValueError('Frame must contain hexadecimal octets') from error
        packet = apx_data.Packet(kind, secrets.randbelow(0xffffffff) + 1, payload=payload, version=self.version)
        return await self.exchange(packet)


class BusyError(ValueError):
    """A retryable local pacing/ownership refusal; no packet was sent."""

    def __init__(self, message, retry_after_ms=500):
        super().__init__(message)
        self.retry_after_ms = retry_after_ms


class SessionExpiredError(ValueError):
    """The lease expired before any packet for this operation was sent."""


@dataclass
class SmallRequest:
    xid: int
    frame: bytes
    expires: float
    result: bytes | None = None


class PersistentBackend(Backend):
    """A connected, interface-bound packet endpoint with bounded inbound events."""
    def __init__(self, config):
        super().__init__(config)
        self.radio = None
        self.receiver = None
        self.pending = {}
        self.small_requests: dict[int, SmallRequest] = {}
        self.queue = deque(maxlen=128)
        self.cursor = 0
        self.changed = asyncio.Event()
        self.seen = {}
        self.permitted = lambda: True
        self.generation = 0
        self.next_send_at = 0.0
        self.admission_waiters = 0

    def _clear_negotiation(self):
        super()._clear_negotiation()
        self.small_requests.clear()

    def _expire_small_requests(self, now):
        self.small_requests = {seq: request for seq, request in self.small_requests.items() if now < request.expires}

    def _pin_small_request(self, packet):
        if not self.capabilities & apx_data.Capability.SMALL_RESULT:
            return
        xid = apx_data.weather_short_request(packet, self.config.radio_id)
        if xid is None:
            return
        now = time.monotonic()
        self._expire_small_requests(now)
        if packet.sequence in self.small_requests or len(self.small_requests) >= MAX_SMALL_REQUEST_SEQUENCES:
            raise ValueError('APX weather request correlation is unavailable')
        request = next((item for item in self.small_requests.values() if item.xid == xid and item.result is None), None)
        if request is None:
            request = SmallRequest(xid, packet.payload, now + SMALL_REQUEST_SECONDS)
        elif request.frame != packet.payload:
            raise ValueError('This APX weather transfer ID is already in use')
        self.small_requests[packet.sequence] = request

    async def close(self):
        self.generation += 1
        task, self.receiver = self.receiver, None
        radio, self.radio = self.radio, None
        pending, self.pending = self.pending, {}
        self._clear_negotiation()
        self.last_result = 'disconnected'
        self.queue.clear()
        for _, future in pending.values():
            if not future.done():
                future.set_exception(OSError('APX connection closed'))
                future.exception()  # A pending socket write may fail before its future is awaited.
        self.changed.set()
        if radio is not None:
            radio.close()
        if task and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def status(self):
        result = await super().status()
        result.update(persistent_receive_available=True, unsolicited_receive_supported=bool(self.radio is not None and result['negotiated_families'] and self.permitted()),
                      next_send_after_ms=self._send_delay_ms(),
                      session_expires_in_ms=max(0, round((SESSION_SECONDS - (time.monotonic() - self.negotiated_at)) * 1000)) if self.capabilities else 0)
        return result

    def _send_delay_ms(self):
        return max(0, math.ceil(1000 * (self.next_send_at - time.monotonic())))

    @staticmethod
    def _spacing(version, datagram_length):
        if version == apx_data.VERSION:
            return LEGACY_SPACING
        # Estimate airtime with the existing SSTV block rate plus IPv4/UDP and a 300 ms guard.
        # USB socket completion says the datagram was submitted to the OS, not that RF drained.
        return 0.55 + math.ceil((datagram_length + 28) / 12) * 0.0204

    async def events(self, after=0, wait=10):
        if type(after) is not int or after < 0 or not 0 <= wait <= 15:
            raise ValueError('Invalid event cursor or wait')
        if self.negotiated_at:
            wait = min(wait, max(0, self.negotiated_at + SESSION_SECONDS - time.monotonic()))
        if wait and not any(e['id'] > after for e in self.queue) and self.radio is not None:
            self.changed.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.changed.wait(), wait)
        return {'events': [dict(e) for e in self.queue if e['id'] > after], 'cursor': self.cursor,
                'connected': self.radio is not None,
                'session_expired': bool(self.negotiated_at and not self._session_current()),
                'gap': bool(self.queue and after and after < self.queue[0]['id'] - 1)}

    def _open(self):
        if self.radio is not None:
            return
        c = self.config
        radio = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            radio.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, (c.interface + '\0').encode())
            radio.bind((c.local_ip, c.port))
            radio.connect((c.gateway, c.port))
            radio.setblocking(False)
        except BaseException:
            radio.close()
            raise
        self.radio = radio
        self.receiver = asyncio.create_task(self._receive(radio))

    async def _receive(self, radio):
        loop = asyncio.get_running_loop()
        try:
            while self.radio is radio:
                raw = await loop.sock_recv(radio, apx_data.MAX_DATAGRAM + 1)
                if self.radio is not radio:
                    break
                try:
                    packet = apx_data.decode(raw)
                except ValueError:
                    continue
                pair = self.pending.get(packet.correlation)
                if pair and packet.kind in (apx_data.Kind.WELCOME, apx_data.Kind.ACK):
                    request, future = pair
                    if future.done():
                        continue
                    try:
                        if request.kind == apx_data.Kind.HELLO:
                            self._accept_welcome(request, packet)
                        elif not apx_data.matches_ack(request, packet):
                            continue
                        else:
                            self.negotiated_at = time.monotonic()
                    except ValueError:
                        continue
                    if not future.done():
                        future.set_result(packet)
                    continue
                if (not self.config.transmit or not self.permitted() or not self._session_current() or
                        packet.version != self.version or
                        not apx_data.supports(self.capabilities, packet.kind)):
                    continue
                now = time.monotonic()
                small = None
                event_payload = packet.payload
                if packet.kind == apx_data.Kind.SMALL_RESULT:
                    self._expire_small_requests(now)
                    small = self.small_requests.get(packet.correlation)
                    if small is None or (small.result is not None and small.result != packet.payload):
                        continue
                    try:
                        event_payload = apx_data.normalise_small_result(
                            packet.payload, dictionary=bool(self.capabilities & apx_data.Capability.WEATHER_DICTIONARY))
                    except apx_data.ProtocolError:
                        continue
                    if len(event_payload) > apx_data.MAX_SMALL_RESULT_PAYLOAD:
                        continue  # Previously deployed APX browser code also enforces this limit.
                receipt_required = apx_data.requires_ack(packet)
                key = (packet.version, packet.sequence)
                self.seen = {key: entry for key, entry in self.seen.items() if now - entry[1] < SESSION_SECONDS}
                previous = self.seen.get(key)
                if previous and previous[0] != raw:
                    continue
                if previous and (not receipt_required or now - previous[2] < LEGACY_SPACING):
                    continue
                if previous is None:
                    if len(self.seen) >= 256:
                        continue
                    family = {apx_data.Kind.KELLY: 'kelly', apx_data.Kind.SSTV: 'sstv',
                              apx_data.Kind.SSTV_BATCH: 'sstv', apx_data.Kind.DNP3: 'dnp3',
                              apx_data.Kind.SMALL_RESULT: 'small_result'}[packet.kind]
                    if small is None or small.result is None:
                        self.cursor += 1
                        event = {'id': self.cursor, 'family': family, 'hex': event_payload.hex(),
                                 'sequence': packet.sequence, 'received_at_ms': round(time.time() * 1000)}
                        if small is not None:
                            event.update(correlation=packet.correlation, xid=small.xid,
                                         wire_bytes=len(packet.payload), packing=packet.payload[4])
                            small.result = packet.payload
                        self.queue.append(event)
                        self.changed.set()
                        self.negotiated_at = now
                # Cache the delivered event before awaiting its receipt write.
                self.seen[key] = (raw, previous[1] if previous else now, now)
                if receipt_required and self.radio is radio and self.permitted():
                    receipt = apx_data.ack(secrets.randbelow(0xffffffff) + 1, packet)
                    await loop.sock_sendall(radio, apx_data.encode(receipt))
        except (OSError, RuntimeError):
            if self.radio is radio:
                await self.close()
                self.last_result = 'transport_error'

    @contextlib.asynccontextmanager
    async def _admit(self):
        if not self.config.transmit or not self.permitted():
            raise ValueError('APX packet transmission is disabled in this session')
        if self.admission_waiters >= 8:
            raise BusyError('An APX exchange is already in progress', max(500, self._send_delay_ms()))
        # Separate browser tabs can acknowledge the same received image. Queue
        # ordinary contention before RF submission, with bounded wait and depth.
        generation = self.generation
        self.admission_waiters += 1
        try:
            await asyncio.wait_for(self.lock.acquire(), timeout=self.config.timeout)
        except asyncio.TimeoutError:
            raise BusyError('APX send queue wait expired', max(500, self._send_delay_ms())) from None
        finally:
            self.admission_waiters -= 1
        try:
            if generation != self.generation:
                raise ValueError('APX connection changed while this request was queued')
            if not self.config.transmit or not self.permitted():
                raise ValueError('APX packet transmission is disabled in this session')
            try:
                yield generation
            except (OSError, RuntimeError, asyncio.CancelledError):
                if generation == self.generation:
                    await self.close()
                    self.last_result = 'transport_error'
                raise
        finally:
            self.lock.release()

    async def hello(self, small_results=False):
        async with self._admit() as generation:
            efficient_caps = CODEC_FAMILIES | apx_data.Capability.WEATHER_SHORT
            small_caps = apx_data.Capability.SMALL_RESULT | apx_data.Capability.WEATHER_DICTIONARY
            sequence = secrets.randbelow(apx_data.MAX_SEQUENCE) + 1
            probes = [apx_data.hello(sequence, efficient_caps | (small_caps if small_results else 0),
                                     version=apx_data.EFFICIENT_VERSION)]
            # Keep the offers consecutive so a gateway can recognize reordered probes.
            if small_results:
                sequence = sequence % apx_data.MAX_SEQUENCE + 1
                probes.append(apx_data.hello(sequence, efficient_caps, version=apx_data.EFFICIENT_VERSION))
            for index, probe in enumerate(probes):
                # A busy conventional radio may hold its first USB datagram for
                # tens of seconds. Keep its correlation alive instead of filling
                # the radio's queue with already-expired fallback offers.
                timeout = min(VERSION_PROBE_TIMEOUT, self.config.timeout * 5) if index == 0 else min(6.0, self.config.timeout)
                reply = await self._persistent_exchange(probe, generation, timeout=timeout,
                                                        close_on_timeout=False)
                if reply['ok']:
                    return reply
            legacy_sequence = sequence % apx_data.MAX_SEQUENCE + 1
            return await self._persistent_exchange(apx_data.hello(legacy_sequence, CODEC_FAMILIES), generation)

    async def exchange(self, packet):
        async with self._admit() as generation:
            if (packet.version == apx_data.EFFICIENT_VERSION and packet.kind == apx_data.Kind.SSTV and
                    packet.payload[2:3] == b'\x01'):
                reply = await self._persistent_exchange(packet, generation,
                                                        timeout=min(START_RECEIPT_TIMEOUT, self.config.timeout),
                                                        close_on_timeout=False)
                if reply['ok']:
                    return reply
                # Repeat the same envelope once so an already accepted START is deduplicated.
                try:
                    return await self._persistent_exchange(packet, generation)
                except SessionExpiredError:
                    # The first START was sent, so this exchange is not safe to replay after a new HELLO.
                    return reply
            return await self._persistent_exchange(packet, generation)

    async def _persistent_exchange(self, packet, generation, *, timeout=None, close_on_timeout=True):
        raw = apx_data.encode(packet)
        hello = packet.kind == apx_data.Kind.HELLO
        delay = self._send_delay_ms()
        if delay:
            await asyncio.sleep(delay / 1000)
        if generation != self.generation:
            raise OSError('APX connection was disconnected before transmission')
        if hello:
            self._clear_negotiation()
        route = await asyncio.to_thread(self._route)
        if generation != self.generation:
            raise OSError('APX connection was disconnected while checking the route')
        if not self.permitted():
            raise ValueError('APX transmission is no longer permitted')
        if not hello:
            self._require_current_session()
            if packet.version != self.version or not apx_data.supports(self.capabilities, packet.kind):
                raise ValueError('Negotiate this frame family with the gateway before sending')
        if not route['ready']:
            await self.close()
            self.last_result = 'route_verification_failed'
            raise ValueError(route['reason'])
        if hello:
            self.queue.clear()  # A newly connected UI must not replay an old transfer.
        else:
            self._pin_small_request(packet)
        self._open()
        loop = asyncio.get_running_loop()
        future = loop.create_future() if hello or apx_data.requires_ack(packet) else None
        if future is not None:
            self.pending[packet.sequence] = (packet, future)
        try:
            await loop.sock_sendall(self.radio, raw)
            self.last_send = time.monotonic()
            self.next_send_at = self.last_send + self._spacing(packet.version, len(raw))
            reply = None
            if future is not None:
                self.last_result = 'sent_waiting_for_correlated_reply'
                try:
                    reply = await asyncio.wait_for(future, self.config.timeout if timeout is None else timeout)
                except asyncio.TimeoutError:
                    if close_on_timeout:
                        await self.close()
                    self.last_result = 'no_correlated_reply'
                    return {'ok': False, 'status': self.last_result, 'sequence': packet.sequence,
                            'delivered_to_recipient': None}
            if generation != self.generation:
                raise OSError('APX connection closed before the exchange completed')
            if reply is None:
                # Local UDP submission alone does not confirm the gateway still has a session.
                self.last_result = 'datagram_sent'
            else:
                self.last_result = 'gateway_codec_negotiated' if hello else 'gateway_envelope_received'
            return {'ok': True, 'status': self.last_result, 'sequence': packet.sequence,
                    'reply_kind': int(reply.kind) if reply else None, 'negotiated_families': self.capabilities,
                    'negotiated_version': self.version,
                    'elapsed_ms': round((time.monotonic() - self.last_send) * 1000),
                    'delivered_to_recipient': None, 'read_by_recipient': None}
        finally:
            self.pending.pop(packet.sequence, None)


def add_args(parser):
    parser.add_argument('--apx-interface', default='', help='experimental APX USB network interface; does not replace Tait serial')
    parser.add_argument('--apx-local-ip', default='', help='actual DHCP/source IPv4 address on the APX USB interface')
    parser.add_argument('--apx-gateway', default='', help='explicit P25 packet gateway for the experimental APX backend')
    parser.add_argument('--apx-port', type=int, default=47025)
    parser.add_argument('--apx-radio-id', type=int, default=0, help='operator-confirmed radio ID; required by the APX console connection')
    parser.add_argument('--apx-enable-tx', action='store_true', help='allow explicitly requested APX application data sessions')
    parser.add_argument('--apx-bt-address', default='', help="APX over Bluetooth PAN: the radio's BT address; --apx-interface is then its bnep interface")
    parser.add_argument('--apx-config', default=str(APX_CONFIG_FILE),
                        help='APX settings written by apx_bt_setup.py; used when no --apx-interface is given')


APX_CONFIG_FILE = Path('/etc/kellypage/apx.json')
_CONFIG_KEYS = {'interface', 'local_ip', 'gateway', 'port', 'radio_id', 'bt_address', 'transmit'}


def config_from_file(path) -> Config | None:
    """The station's APX settings from apx_bt_setup.py, so an installed bridge needs no unit change."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        print(f'[apx] ignoring {path}: {error}', flush=True)
        return None
    if not isinstance(data, dict) or data.keys() - _CONFIG_KEYS:
        print(f'[apx] ignoring {path}: unexpected settings', flush=True)
        return None
    defaults = {}
    try:
        return Config(**{**defaults, **data})
    except (TypeError, ValueError) as error:
        print(f'[apx] ignoring {path}: {error}', flush=True)
        return None


def from_args(args):
    if not getattr(args, 'apx_interface', '') and getattr(args, 'apx_config', ''):
        config = config_from_file(args.apx_config)
        if config is not None:
            print(f'[apx] {"Bluetooth" if config.bt_address else "USB"} APX radio {config.radio_id} on {config.interface} '
                  f'from {args.apx_config}', flush=True)
            return PersistentBackend(config)
    return PersistentBackend(Config(interface=getattr(args, 'apx_interface', ''), local_ip=getattr(args, 'apx_local_ip', ''),
                          gateway=getattr(args, 'apx_gateway', ''), port=getattr(args, 'apx_port', 47025),
                          transmit=getattr(args, 'apx_enable_tx', False), radio_id=getattr(args, 'apx_radio_id', 0),
                          bt_address=getattr(args, 'apx_bt_address', '')))


async def http(reader, writer, hub, method, url, headers):
    """APX-only API, same-origin, with an explicit header against ambient CSRF."""
    status, result = '200 OK', {}
    expected = getattr(hub.args, 'token', '') or ''
    supplied = headers.get('x-kelly-token', '')
    origin = headers.get('origin', '')
    host = headers.get('host', '')
    scheme = 'https' if writer.get_extra_info('ssl_object') else 'http'
    try:
        parsed_host = urlsplit(scheme + '://' + host)
        parsed_origin = urlsplit(origin) if origin else None
        host_valid = bool(parsed_host.hostname and parsed_host.port is not None or parsed_host.hostname)
        host_valid = host_valid and not any((parsed_host.username, parsed_host.password, parsed_host.path, parsed_host.query, parsed_host.fragment))
        same_origin = host_valid and (not origin or (
            parsed_origin.scheme == scheme and parsed_origin.netloc == host and
            not any((parsed_origin.username, parsed_origin.password, parsed_origin.path not in ('', '/'), parsed_origin.query, parsed_origin.fragment))))
        token_matches = hmac.compare_digest(supplied.encode('utf-8'), expected.encode('utf-8'))
    except (ValueError, UnicodeError):
        same_origin = token_matches = False
        parsed_host = None
    peer = writer.get_extra_info('peername')
    try:
        local = bool(peer and ipaddress.ip_address(peer[0]).is_loopback)
    except ValueError:
        local = False
    tokenless_local = local and parsed_host and parsed_host.hostname in ('localhost', '127.0.0.1', '::1')
    if not same_origin or headers.get('x-kelly-apx') != '1' or (expected and not token_matches) or (not expected and not tokenless_local):
        status, result = '403 Forbidden', {'ok': False, 'error': 'APX API requires same-origin access and the bridge token header'}
    elif method == 'GET' and url.path == '/api/apx/status':
        result = await hub.apx.status()
    elif method == 'GET' and url.path == '/api/apx/events':
        if not hub.apx_transmit_allowed():
            status, result = '403 Forbidden', {'ok': False, 'error': 'Radio data access is not available in this session'}
        else:
            try:
                from urllib.parse import parse_qs
                query = parse_qs(url.query)
                result = await hub.apx.events(int(query.get('after', ['0'])[0]), float(query.get('wait', ['10'])[0]))
            except (ValueError, TypeError):
                status, result = '400 Bad Request', {'ok': False, 'error': 'Invalid APX event cursor or wait'}
    elif method == 'POST' and url.path in ('/api/apx/hello', '/api/apx/send', '/api/apx/disconnect'):
        if url.path != '/api/apx/disconnect' and not hub.apx_transmit_allowed():
            status, result = '403 Forbidden', {'ok': False, 'error': 'Radio data transmission is not available in this session'}
        else:
            try:
                if headers.get('transfer-encoding'):
                    raise ValueError('Chunked APX requests are not supported')
                length = int(headers.get('content-length', '0'))
                if not 2 <= length <= 1536:
                    raise ValueError('APX request body must be 2..1536 bytes')
                request = json.loads((await asyncio.wait_for(reader.readexactly(length), 3)).decode('utf-8'))
                if not isinstance(request, dict):
                    raise ValueError('APX request body must be an object')
                if url.path == '/api/apx/disconnect':
                    if request:
                        raise ValueError('Disconnect request body must be empty')
                    await hub.apx.close()
                    result = {'ok': True, 'status': 'disconnected'}
                elif url.path == '/api/apx/hello':
                    if request.keys() - {'small_results'} or type(request.get('small_results', False)) is not bool:
                        raise ValueError('HELLO request may specify only boolean small_results')
                    result = await hub.apx.hello(**request)
                else:
                    if set(request) != {'family', 'hex'}:
                        raise ValueError('Frame request needs only family and hex')
                    result = await hub.apx.send(request['family'], request['hex'])
            except BusyError as error:
                status, result = '409 Conflict', {'ok': False, 'error': str(error), 'retry_after_ms': error.retry_after_ms}
            except SessionExpiredError as error:
                status = '410 Gone'
                result = {'ok': False, 'error': str(error), 'code': 'apx_session_expired'}
            except (ValueError, TypeError, KeyError, UnicodeError, asyncio.IncompleteReadError, asyncio.TimeoutError) as error:
                status, result = '400 Bad Request', {'ok': False, 'error': str(error)[:180] or type(error).__name__}
            except (OSError, RuntimeError):
                status, result = '503 Service Unavailable', {'ok': False, 'error': 'Could not open the configured APX USB socket; check interface, address and binding permissions'}
    else:
        status, result = '405 Method Not Allowed', {'ok': False, 'error': 'Unsupported APX operation'}
    body = json.dumps(result).encode('utf-8')
    writer.write(f'HTTP/1.1 {status}\r\nContent-Type: application/json\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n'.encode() + body)
    await writer.drain()
    writer.close()
