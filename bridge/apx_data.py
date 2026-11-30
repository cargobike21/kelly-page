"""Experimental Kelly application datagrams for a verified radio IP link.

One UDP datagram contains one network-byte-order header and one payload.
The 16-byte header is magic (KAPX), version, kind, payload length, sequence,
and correlation. A zero correlation means this is an initial packet.
Sequences are nonzero uint32s, allocated independently by each peer.

This module only encodes, validates, and correlates datagrams. The caller
validates the peer, applies service policy, and decides when to send.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import IntEnum, IntFlag
import json
import math
import struct
import zlib


MAGIC = b"KAPX"
VERSION = 1
EFFICIENT_VERSION = 2
MAX_PAYLOAD = 320
DEFAULT_BATCH_PAYLOAD = 448
MAX_BATCH_PAYLOAD = 1024
MAX_SMALL_RESULT_PAYLOAD = 448
MAX_SMALL_RESULT_BODY = 16 * 1024
# This immutable sequence of ASCII bytes defines the v1 weather dictionary.
_WEATHER_DICTIONARY = (b'{"app":"wx","place":"","lat":,"lon":,"via":"","sent":,"now":{"t":,"feels":,"hum":,'
                       b'"day":,"code":,"wind":,"dir":,"gust":,"rain":,"at":"00:00"},"hours":[[],[],[]],'
                       b'"days":[["2026-12-00",]],"sun":["00:00","00:00"],"alerts":[]}')
_WEATHER_DICT_ID = zlib.adler32(_WEATHER_DICTIONARY).to_bytes(4, "big")
MAX_SEQUENCE = (1 << 32) - 1
_HEADER = struct.Struct("!4sBBHII")
_CAPABILITIES = struct.Struct("!I")
MAX_DATAGRAM = _HEADER.size + MAX_BATCH_PAYLOAD


class Kind(IntEnum):
    HELLO = 1
    WELCOME = 2
    ACK = 3
    KELLY = 4
    SSTV = 5
    DNP3 = 6
    SSTV_BATCH = 7
    SMALL_RESULT = 8


class Capability(IntFlag):
    NONE = 0
    KELLY = 1
    SSTV = 2   # The existing SSTV transport also carries KF file containers.
    DNP3 = 4
    WEATHER_SHORT = 8  # Compact weather requests carried by the SSTV family.
    SMALL_RESULT = 16  # One complete weather KF in a correlated v2 datagram.
    WEATHER_DICTIONARY = 32  # KF method 2 with the fixed weather dictionary.


_FAMILY = {Kind.KELLY: Capability.KELLY, Kind.SSTV: Capability.SSTV,
           Kind.DNP3: Capability.DNP3, Kind.SSTV_BATCH: Capability.SSTV,
           Kind.SMALL_RESULT: Capability.SMALL_RESULT}
_PAYLOAD_LIMITS = {Kind.SSTV_BATCH: MAX_BATCH_PAYLOAD, Kind.SMALL_RESULT: MAX_SMALL_RESULT_PAYLOAD}
_V1_CAPABILITIES = int(Capability.KELLY | Capability.SSTV | Capability.DNP3)
_V2_CAPABILITIES = _V1_CAPABILITIES | int(Capability.WEATHER_SHORT | Capability.SMALL_RESULT | Capability.WEATHER_DICTIONARY)
# Both inner protocols limit their frame body to 240 bytes.
_MAX_INNER_PAYLOAD = 240
_KELLY_MIN_BODY = {1: 3, 2: 10, 3: 11, 4: 7, 5: 7, 6: 8, 7: 8,
                   8: 3, 9: 5, 10: 5, 11: 9, 12: 8, 14: 12, 15: 6}


class ProtocolError(ValueError):
    """Invalid datagram or reply for the current request."""


@dataclass(frozen=True)
class Packet:
    kind: Kind
    sequence: int
    correlation: int = 0
    payload: bytes = b""
    version: int = VERSION


def _capabilities(value: Capability | int, version: int = EFFICIENT_VERSION) -> Capability:
    allowed = _V1_CAPABILITIES if version == VERSION else _V2_CAPABILITIES
    if not isinstance(value, int) or isinstance(value, bool) or value < 0 or value & ~allowed:
        raise ProtocolError("unknown capability bits")
    if value & Capability.WEATHER_SHORT and not value & Capability.SSTV:
        raise ProtocolError("WEATHER_SHORT requires SSTV")
    if value & Capability.SMALL_RESULT and not value & Capability.WEATHER_SHORT:
        raise ProtocolError("SMALL_RESULT requires WEATHER_SHORT")
    if value & Capability.WEATHER_DICTIONARY and not value & Capability.SMALL_RESULT:
        raise ProtocolError("WEATHER_DICTIONARY requires SMALL_RESULT")
    return Capability(value)


def _read_capabilities(payload: bytes, version: int) -> Capability:
    if len(payload) != _CAPABILITIES.size:
        raise ProtocolError("invalid capability payload length")
    return _capabilities(_CAPABILITIES.unpack(payload)[0], version)


def _dnp3_crc_ok(body: bytes, check: bytes) -> bool:
    # Kelly, SSTV, and DNP3 all use the DNP3 CRC. The Pi bridge ships without
    # the gateway's scripts/dnp3.py, so keep the check local to this codec.
    crc = 0
    for octet in body:
        crc ^= octet
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA6BC if crc & 1 else 0)
    return (crc ^ 0xFFFF).to_bytes(2, "little") == check


def _validate_frame(kind: Kind, frame: bytes) -> None:
    if kind == Kind.KELLY:
        if len(frame) < 6 or frame[:2] != b"\xA5K":
            raise ProtocolError("invalid Kelly frame header")
        minimum = _KELLY_MIN_BODY.get(frame[2])
        if (minimum is None or not minimum <= frame[3] <= _MAX_INNER_PAYLOAD or
                len(frame) != frame[3] + 6 or not _dnp3_crc_ok(frame[2:-2], frame[-2:])):
            raise ProtocolError("invalid Kelly frame")
    elif kind == Kind.SSTV:
        if (len(frame) < 9 or frame[:2] != b"\xA5S" or not 1 <= frame[2] <= 6 or
                frame[6] > _MAX_INNER_PAYLOAD or len(frame) != frame[6] + 9 or
                not _dnp3_crc_ok(frame[2:-2], frame[-2:])):
            raise ProtocolError("invalid SSTV frame")
    elif kind == Kind.DNP3:
        if len(frame) < 10 or frame[:2] != b"\x05\x64" or frame[2] < 5:
            raise ProtocolError("invalid DNP3 header")
        user_length = frame[2] - 5
        if (len(frame) != 10 + user_length + 2 * ((user_length + 15) // 16) or
                not _dnp3_crc_ok(frame[:8], frame[8:10])):
            raise ProtocolError("invalid DNP3 frame length or header CRC")
        offset = 10
        while user_length:
            block_length = min(user_length, 16)
            end = offset + block_length
            if not _dnp3_crc_ok(frame[offset:end], frame[end:end + 2]):
                raise ProtocolError("invalid DNP3 block CRC")
            offset = end + 2
            user_length -= block_length


def _kind(value: Kind | int) -> Kind:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ProtocolError("invalid packet kind")
    try:
        return Kind(value)
    except ValueError as error:
        raise ProtocolError("unknown packet kind") from error


def _validate_batch_frame(frame: bytes) -> None:
    _validate_frame(Kind.SSTV, frame)
    if frame[2] == 1:
        raise ProtocolError("SSTV START requires an individual packet and receipt")


def _json_object(data: bytes) -> dict:
    def finite_float(token: str) -> float:
        number = float(token)
        if not math.isfinite(number):
            raise ValueError("non-finite JSON number")
        return number

    def unique_keys(pairs: list) -> dict:
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON key")
        return obj

    try:
        obj = json.loads(data.decode("utf-8"), parse_float=finite_float, parse_constant=finite_float,
                         object_pairs_hook=unique_keys)
    except (ValueError, RecursionError) as error:
        raise ProtocolError("invalid KF JSON") from error
    if not isinstance(obj, dict):
        raise ProtocolError("expected a KF JSON object")
    # Keep a predictable nesting limit regardless of the Python decoder's stack limit.
    containers = [(obj, 1)]
    while containers:
        container, depth = containers.pop()
        if depth > 64:
            raise ProtocolError("KF JSON exceeds nesting limit")
        children = container.values() if isinstance(container, dict) else container
        containers.extend((child, depth + 1) for child in children if isinstance(child, (dict, list)))
    return obj


def weather_short_request(packet: Packet, radio_id: int) -> int | None:
    """Return the xid of one source-addressed compact wx request eligible for a result."""
    if (packet.version != EFFICIENT_VERSION or packet.correlation or
            packet.kind not in (Kind.SSTV, Kind.SSTV_BATCH) or
            type(radio_id) is not int or not 1 <= radio_id <= 0xFFFFFF):
        return None
    frame = packet.payload
    # One frame also covers a one-frame batch. The SSTV length/CRC check below
    # rejects concatenated frames, which would make the outer correlation ambiguous.
    if (not isinstance(frame, bytes) or len(frame) < 14 or len(frame) != frame[6] + 9 or frame[2] != 6 or
            not frame[3] or frame[4:6] != b"\x0a\x02" or
            int.from_bytes(frame[7:10], "big") != radio_id or frame[10:12] != b"\x83\x03"):
        return None
    try:
        _validate(packet)
        args = frame[12:-2]
        if args and "op" in _json_object(args):
            return None
    except ProtocolError:
        return None
    return frame[3]


def _read_small_result(payload: bytes, payload_limit: int, dictionary: bool) -> tuple[int, bytes, dict]:
    if (not isinstance(payload, bytes) or not 16 <= len(payload) <= payload_limit or
            payload[:4] != b"KF\x01\x04" or payload[4] not in (0, 1, 2)):
        raise ProtocolError("invalid small result KF header or length")
    method = payload[4]
    if method == 2 and not dictionary:
        raise ProtocolError("KF method 2 requires WEATHER_DICTIONARY")
    size, crc = struct.unpack_from("!II", payload, 5)
    if not 0 < size <= MAX_SMALL_RESULT_BODY:
        raise ProtocolError("invalid small result KF body size")
    offset = 13
    for limit in (16, 120, 120):  # KF model, name and note, in UTF-8 bytes
        if offset >= len(payload):
            raise ProtocolError("truncated KF metadata")
        length = payload[offset]
        end = offset + 1 + length
        if length > limit or end > len(payload):
            raise ProtocolError("invalid KF metadata length")
        try:
            payload[offset + 1:end].decode("utf-8")
        except UnicodeDecodeError as error:
            raise ProtocolError("invalid KF metadata encoding") from error
        offset = end
    body = payload[offset:]
    if method:
        if method == 2:
            # zlib also accepts a non-dictionary stream when supplied a dictionary.
            # The packing tag specifically requires FDICT and this dictionary ID.
            if len(body) < 6 or not body[1] & 0x20 or body[2:6] != _WEATHER_DICT_ID:
                raise ProtocolError("invalid weather dictionary ID")
            inflater = zlib.decompressobj(zdict=_WEATHER_DICTIONARY)
        else:
            inflater = zlib.decompressobj()
        try:
            body = inflater.decompress(body, size + 1)
        except zlib.error as error:
            raise ProtocolError("invalid KF zlib stream") from error
        if not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
            raise ProtocolError("incomplete, oversized or trailing KF zlib data")
    if len(body) != size or zlib.crc32(body) != crc:
        raise ProtocolError("KF length or CRC-32 mismatch")
    result = _json_object(body)
    if result.get("app") != "wx":
        raise ProtocolError("small result requires a weather object")
    return offset, body, result


def validate_small_result(payload: bytes) -> dict:
    """Verify a wire-format small result. The endpoint checks its negotiated capabilities."""
    return _read_small_result(payload, MAX_SMALL_RESULT_PAYLOAD, dictionary=True)[2]


def encode_small_result(payload: bytes, *, dictionary: bool = False) -> bytes:
    """Pack a standard weather KF for transmission, retaining its exact body and metadata."""
    # A standard stored KF can have 16 header/length bytes and 256 bytes of metadata.
    offset, body, _ = _read_small_result(payload, MAX_SMALL_RESULT_BODY + 272, dictionary=False)
    if dictionary:
        compressor = zlib.compressobj(level=9, zdict=_WEATHER_DICTIONARY)
        compressed = compressor.compress(body) + compressor.flush()
        if len(compressed) < len(payload) - offset:
            payload = payload[:4] + b"\x02" + payload[5:offset] + compressed
    if len(payload) > MAX_SMALL_RESULT_PAYLOAD:
        raise ProtocolError("encoded small result exceeds the wire limit")
    return payload


def normalise_small_result(payload: bytes, *, dictionary: bool = False) -> bytes:
    """Verify packing against negotiation and return a standard KF for the browser."""
    offset, body, _ = _read_small_result(payload, MAX_SMALL_RESULT_PAYLOAD, dictionary)
    if payload[4] != 2:
        return payload
    compressed = zlib.compress(body, level=9)
    method, content = (1, compressed) if len(compressed) < len(body) else (0, body)
    return payload[:4] + bytes([method]) + payload[5:offset] + content


def pack_sstv_batch(frames: Iterable[bytes], *, max_payload: int = DEFAULT_BATCH_PAYLOAD) -> bytes:
    """Pack whole validated SSTV frames in order, subject to the sender's size limit."""
    if type(max_payload) is not int or not 1 <= max_payload <= MAX_BATCH_PAYLOAD:
        raise ProtocolError("invalid SSTV batch payload limit")
    payload = bytearray()
    for frame in frames:
        if not isinstance(frame, bytes) or len(payload) + len(frame) > max_payload:
            raise ProtocolError("invalid SSTV batch frame or exceeded payload limit")
        _validate_batch_frame(frame)
        payload.extend(frame)
    if not payload:
        raise ProtocolError("empty SSTV batch")
    return bytes(payload)


def unpack_sstv_batch(payload: bytes) -> tuple[bytes, ...]:
    """Return complete, CRC-checked frames, rejecting the entire malformed batch."""
    if not isinstance(payload, bytes) or not 1 <= len(payload) <= MAX_BATCH_PAYLOAD:
        raise ProtocolError("invalid SSTV batch payload")
    frames = []
    offset = 0
    while offset < len(payload):
        if len(payload) - offset < 9:
            raise ProtocolError("truncated SSTV batch frame")
        end = offset + payload[offset + 6] + 9
        frame = payload[offset:end]
        _validate_batch_frame(frame)
        frames.append(frame)
        offset = end
    return tuple(frames)


def _check_version(version: int) -> None:
    if type(version) is not int or version not in (VERSION, EFFICIENT_VERSION):
        raise ProtocolError("unknown datagram version")


def _check_sequence(value: int, minimum: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= MAX_SEQUENCE:
        raise ProtocolError("invalid sequence or correlation")


def _validate(packet: Packet) -> Kind:
    kind = _kind(packet.kind)
    _check_version(packet.version)
    _check_sequence(packet.sequence, 1)
    _check_sequence(packet.correlation, 0)
    if kind in (Kind.SSTV_BATCH, Kind.SMALL_RESULT) and packet.version != EFFICIENT_VERSION:
        raise ProtocolError(f"{kind.name} requires version 2")
    limit = _PAYLOAD_LIMITS.get(kind, MAX_PAYLOAD)
    if not isinstance(packet.payload, bytes) or len(packet.payload) > limit:
        raise ProtocolError("invalid payload type or length")
    if kind == Kind.HELLO and packet.correlation:
        raise ProtocolError("HELLO must have zero correlation")
    if kind in (Kind.WELCOME, Kind.ACK, Kind.SMALL_RESULT) and not packet.correlation:
        raise ProtocolError("missing reply correlation")
    if kind in (Kind.HELLO, Kind.WELCOME):
        _read_capabilities(packet.payload, packet.version)
    elif kind == Kind.ACK:
        if packet.payload:
            raise ProtocolError("ACK must have an empty payload")
    elif kind == Kind.SSTV_BATCH:
        unpack_sstv_batch(packet.payload)
    elif kind == Kind.SMALL_RESULT:
        validate_small_result(packet.payload)
    else:
        _validate_frame(kind, packet.payload)
    return kind


def encode(packet: Packet) -> bytes:
    """Encode a validated packet, without a serial terminator."""
    kind = _validate(packet)
    return _HEADER.pack(MAGIC, packet.version, kind, len(packet.payload), packet.sequence, packet.correlation) + packet.payload


def decode(datagram: bytes) -> Packet:
    """Read exactly one datagram. Invalid input raises ProtocolError."""
    if not isinstance(datagram, bytes) or not _HEADER.size <= len(datagram) <= MAX_DATAGRAM:
        raise ProtocolError("invalid datagram type or length")
    magic, version, kind, length, sequence, correlation = _HEADER.unpack_from(datagram)
    if magic != MAGIC:
        raise ProtocolError("unknown datagram magic")
    if length != len(datagram) - _HEADER.size:
        raise ProtocolError("payload length does not match datagram")
    packet = Packet(_kind(kind), sequence, correlation, datagram[_HEADER.size:], version)
    _validate(packet)
    return packet


def hello(sequence: int, capabilities: Capability, *, version: int = VERSION) -> Packet:
    """Ask which of the offered application families this peer accepts."""
    _check_sequence(sequence, 1)
    _check_version(version)
    return Packet(Kind.HELLO, sequence, payload=_CAPABILITIES.pack(_capabilities(capabilities, version)), version=version)


def welcome(sequence: int, request: Packet, available: Capability) -> Packet:
    """Reply with the intersection of the offered and available families."""
    _check_sequence(sequence, 1)
    if _validate(request) != Kind.HELLO:
        raise ProtocolError("WELCOME requires a HELLO request")
    accepted = _read_capabilities(request.payload, request.version) & _capabilities(available)
    return Packet(Kind.WELCOME, sequence, request.sequence, _CAPABILITIES.pack(accepted), request.version)


def negotiated(request: Packet, reply: Packet) -> Capability:
    """Read capabilities from a matching WELCOME after caller peer validation."""
    if (_validate(request) != Kind.HELLO or _validate(reply) != Kind.WELCOME or
            reply.version != request.version or reply.correlation != request.sequence):
        raise ProtocolError("WELCOME does not match HELLO")
    accepted = _read_capabilities(reply.payload, reply.version)
    if accepted & ~_read_capabilities(request.payload, request.version):
        raise ProtocolError("WELCOME includes unoffered capabilities")
    return accepted


def supports(capabilities: Capability, kind: Kind) -> bool:
    """Check whether a data family is available on the negotiated link."""
    return bool(_capabilities(capabilities) & _FAMILY.get(_kind(kind), Capability.NONE))


def requires_ack(packet: Packet) -> bool:
    """Return whether the accepted application packet takes a KAPX receipt."""
    return _validate(packet) in (Kind.KELLY, Kind.SSTV, Kind.DNP3, Kind.SMALL_RESULT)


def ack(sequence: int, request: Packet) -> Packet:
    """Acknowledge an accepted data frame at this application endpoint."""
    _check_sequence(sequence, 1)
    if not requires_ack(request):
        raise ProtocolError("ACK requires an individual application data frame")
    return Packet(Kind.ACK, sequence, request.sequence, version=request.version)


def matches_ack(request: Packet, reply: Packet) -> bool:
    """Match an ACK to its data packet after caller peer validation."""
    return (requires_ack(request) and _validate(reply) == Kind.ACK and
            reply.version == request.version and reply.correlation == request.sequence)
