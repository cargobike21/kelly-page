# Experimental Kelly data over APX USB

The APX USB connection presents an IP interface on Linux. The Kelly bridge can use that interface for experimental, targeted UDP exchanges with a compatible gateway. See [APX setup](APX-SETUP.md) before enabling a bench session.

## Integration boundary

| Kelly function | APX path |
| --- | --- |
| Connection status | Report USB and route readiness, gateway negotiation, and accepted application families as separate facts. |
| Kelly messages and status | Carry complete `KellyFrame` bytes. Route only the inner message types approved by gateway policy. An integrated UI can use `addMessage()` or `addStatus()` after decoding an application event. |
| SSTV and Kelly files | Carry one complete SSTV frame in v1 or one or more complete frames in a negotiated v2 batch. V2 peers can also negotiate a single-datagram reply for compact weather requests. |
| DNP3 | Carry one complete DNP3 data-link frame. Endpoint, operation and simulator restrictions belong to the gateway's application handler. |
| Motorola native TMS | Verify access through a distinct APX application path before presenting it in Kelly. Existing gateway TMS receipts belong to native TMS transmissions. |
| Channel and volume controls, PTT, CCR, programming and radio measurements | Require their own APX interfaces and evidence. |

`js/transport.js` moves a stream of CCDI bytes. `js/app.js` probes that stream during connection, and `sendKellyFrame()` can change Tait radio modes before transmitting. An APX application backend connects above those paths, where Kelly adds a message or dispatches a data frame. Application sends still require entitlement and gateway policy checks. The Tait bridge and LoRa services have their own connection paths.

## Wire format v1

One UDP datagram contains a 16-byte header and a payload of at most 320 bytes. Integers use network byte order. One application packet carries one complete frame and preserves its inner CRC. Omit serial framing characters around that frame. The existing `KPAPX1:` one-shot nonce probe has a separate format.

| Offset | Bytes | Field |
| --- | --- | --- |
| 0 | 4 | ASCII `KAPX` |
| 4 | 1 | Version `1` |
| 5 | 1 | Packet kind |
| 6 | 2 | Exact payload length |
| 8 | 4 | Sender's nonzero packet sequence |
| 12 | 4 | Peer sequence for a reply, or zero for an initial packet |

| Kind | Value | Payload and correlation |
| --- | --- | --- |
| `HELLO` | 1 | Four-byte capability mask. Correlation is zero. |
| `WELCOME` | 2 | Four-byte mask containing the intersection of the offered and available families. Correlation is the `HELLO` sequence. |
| `ACK` | 3 | Empty. Correlation is the accepted application packet sequence. |
| `KELLY` | 4 | Complete `p25x_kelly.py` / `CCDI.KellyFrame` frame, up to 246 bytes. |
| `SSTV` | 5 | Complete `p25x_sstv.py` / `js/sstv.js` frame, up to 249 bytes. |
| `DNP3` | 6 | Complete DNP3 data-link frame, up to 292 bytes. |

Capability bits `0x01`, `0x02` and `0x04` identify `KELLY`, `SSTV` and `DNP3`. A peer may offer or accept zero families. Unknown versions, kinds, capabilities, malformed lengths and invalid inner CRCs are rejected. `WELCOME` confirms a correlated exchange and identifies codec families. It leaves feature support and delivery status to the application. A `KAPX` `ACK` means the receiving endpoint accepted one application frame. Final recipient delivery, message read status and file completion have their own evidence.

## Negotiating v2

An efficient-mode client sends a version `2` `HELLO`. The gateway echoes the version in its `WELCOME` and returns the intersection of the capability masks. The client verifies the source, version, offered capabilities and correlation, then uses that version throughout the session. A v2 peer can offer `WEATHER_SHORT` (bit `0x08`) alongside `SSTV` to indicate support for compact weather requests. Adding `SMALL_RESULT` (bit `0x10`) offers single-datagram weather replies. A valid mask containing `SMALL_RESULT` includes both `WEATHER_SHORT` and `SSTV`. The sender uses only capabilities present in the matching `WELCOME`.

The optional v2 `WEATHER_DICTIONARY` bit (`0x20`) requires `SMALL_RESULT`. It allows KF packing method 2 on small weather results. Unrecognized offer bits cause older gateways to discard the probe. An opted-in client offering all families first sends mask `0x3f`, then on timeout retries v2 with mask `0x0f`, then v1 with mask `0x07`. Give each successive probe the next sequence, wrapping from `0xFFFFFFFF` to `1`. A new gateway answers a v1 request with a v1 `WELCOME`. Application receivers check the packet version, family and packing against the active negotiation for that peer. Ignore a delayed handshake response for an earlier attempt.

## Sending SSTV batches

V2 retains the 16-byte header and kinds 1 through 6. Kind `7` (`SSTV_BATCH`) requires the negotiated SSTV capability. Its payload concatenates one or more complete SSTV frames in transmission order. For each frame, byte 6 gives its body length and the full frame occupies that length plus 9 bytes. The payload contains no count, padding or separators. A receiver checks every frame's length, type and CRC and consumes the payload exactly before dispatching any frames.

Each sender transmits `START` in an individual `SSTV` packet and waits for its matching KAPX receipt before sending that transfer's `DATA` or `END`. This applies to both directions, including a replacement `START` requested by an SSTV `NACK`. A receiver rejects an entire batch containing a `START` at any position. The opening receipt establishes that the new transfer reached the peer before its chunks could be attributed to an earlier transfer using the same byte-sized SSTV ID. A sender retrying an opening after receipt loss must bound its attempts and replay the same packet sequence and bytes. If those attempts expire, fail the opening and discard its queued continuation.

The default sender payload ceiling is 448 bytes. Two DATA frames with 208-byte chunks occupy 434 payload bytes. At the ceiling, the 16-byte KAPX header, 8-byte UDP header and 20-byte IPv4 header bring the packet to 492 bytes, below the 512-byte bench target. IPv4 options increase the header length. Legacy 240-byte chunks still fit individually.

Every v2 decoder accepts batches up to 1,024 payload bytes, or 1,068 bytes with the same headers. This wire limit is available for explicit experiments. Radio delivery at that size remains unverified. The handshake and the USB interface MTU do not establish the effective radio path MTU. Before increasing the sender ceiling, check for fragmentation or drops and compare completion time and retransmissions.

The receiver sends no KAPX `ACK` for a batch, including a one-frame batch. Individual `KELLY`, `SSTV` and `DNP3` packets still use the original KAPX receipt in the negotiated version. The SSTV transfer uses its existing `END`, missing-chunk `NACK`, and final `ACK` after reassembly and CRC-32 verification. A batch can also carry the transfer feedback itself. A compact `SHORT` request uses its existing application reply rules.

Pace batch transmission to the radio's outbound queue. Start the SSTV completion timer when the batch containing `END` has been sent, and allow for the remaining link queue and return path before retransmitting. Loss of one datagram can remove several chunks. The SSTV receiver requests missing chunks by their original indexes, and the sender can repack them for retry.

The Pi browser starts its timer after the bridge reports submission. The dashboard currently starts its downlink timer when it submits `END` to the relay. An extended voice hold can therefore exhaust the dashboard's retry budget before the radio gets an opportunity to answer. For timing comparisons, record both the sender's result and the receiver's completed transfer.

## Single-datagram weather replies

Kind `8` (`SMALL_RESULT`) carries a complete KF for a compact weather request. It uses the v2 header and the negotiated `SMALL_RESULT` capability. The gateway assigns a new sequence to the result and puts the **outer sequence of the matching request** in its correlation field. Both values must be nonzero.

An eligible request contains exactly one SSTV `SHORT` frame, sent in either `SSTV` or a one-frame `SSTV_BATCH` packet with zero correlation. The frame has a nonzero transfer ID, KF MIME ID 10, source-only address flags (2), and the requesting radio's 24-bit ID. Its compact KF data starts with `83 03` (weather operation), optionally followed by a UTF-8 JSON arguments object without an `op` field. The receiver associates the outer sequence with the live request under the negotiated peer and session. This lets requests that reuse a byte-sized SSTV ID keep distinct correlations.

The wire payload is at most **448 bytes**, including all KF fields. The KF header is `4b 46 01 04` (full KF version 1, application result kind 4), then packing method (0 stored, 1 zlib, 2 negotiated weather dictionary), original body length and CRC-32 (four bytes each, big endian), and three length-prefixed UTF-8 fields (model at most 16 bytes, name and note at most 120 bytes each). The remainder is the stored body or one complete zlib stream. The declared and decoded body lengths must match and be at most 16,384 bytes. Check the original body CRC-32 and decode a UTF-8 JSON object with `"app":"wx"`. Reject truncated or trailing data, duplicate JSON keys, non-finite numbers, and JSON nesting over 64 containers.

Method 2 compresses the original JSON bytes using a zlib wrapper with its FDICT flag set. The four-byte big-endian dictionary ID is `19 77 3d 55` (Adler-32). The fixed dictionary is the following 222 ASCII bytes on one line, excluding the line ending.

```text
{"app":"wx","place":"","lat":,"lon":,"via":"","sent":,"now":{"t":,"feels":,"hum":,"day":,"code":,"wind":,"dir":,"gust":,"rain":,"at":"00:00"},"hours":[[],[],[]],"days":[["2026-12-00",]],"sun":["00:00","00:00"],"alerts":[]}
```

The sender selects method 2 only when negotiated and smaller than the existing packing. The Pi verifies the dictionary ID, full stream, length and CRC, then delivers the original JSON bytes in a standard method 0 or 1 KF to the browser. The KF version, application kind, metadata, declared body size and original CRC survive repacking. The browser's 448-byte KF limit also applies to that standard representation. The gateway uses a 378-byte sender target for the small result, giving a 422-byte IPv4 packet with the 16-byte KAPX, 8-byte UDP and 20-byte IPv4 headers. A 439-byte KF occupies 483 IPv4 bytes.

Once the receiving application endpoint validates the complete object, matches the pending request and accepts it for delivery, it sends one empty v2 `ACK` correlated to the **result sequence**. This receipt confirms acceptance at the endpoint. On receipt loss the gateway can replay the identical result sequence and bytes within a bounded retry window. The receiver suppresses duplicate delivery and can repeat the receipt. A result with an unknown correlation, conflicting bytes, invalid KF or unnegotiated kind earns no receipt. The sender uses the existing weather reply path when the bit is absent, the request is ineligible or the complete KF exceeds the limit.

## Codec use

`apx_data.py` defaults to v1 for existing callers. Use `hello(sequence, caps, version=EFFICIENT_VERSION)` to offer v2. `welcome()` mirrors the request version, and `negotiated()` returns accepted bits. Use `pack_sstv_batch(frames)` to pack the selected frames under the default 448-byte ceiling, then construct a `Packet(Kind.SSTV_BATCH, sequence, payload=payload, version=2)`. The packer raises `ProtocolError` if the selected frames exceed the ceiling. `unpack_sstv_batch(payload)` returns the ordered tuple of frames. `requires_ack(packet)`, `ack()` and `matches_ack()` implement the receipt rules. Socket receivers can read `MAX_DATAGRAM + 1` bytes to detect an oversize datagram before decoding it.

`weather_short_request(packet, radio_id)` returns the eligible request's inner transfer ID or `None`. `validate_small_result(payload)` returns the verified weather object. Use `encode_small_result(standard_kf, dictionary=negotiated_bit)` to select the on-air representation and put its bytes in `Packet(Kind.SMALL_RESULT, sequence, request.sequence, payload, version=2)`. Both `encode()` and `decode()` validate the KF. The receiver calls `normalise_small_result(payload, dictionary=negotiated_bit)` before delivering a standard KF. Both helpers default to ordinary packing when the dictionary argument is omitted.

The caller binds to the selected USB interface and address, verifies the expected peer and route, and bounds exchange time. The gateway derives the subscriber ID and site from its validated RF ingress and checks them against the bench allowlist. Treat packet sequence as a correlation value under that peer identity. Use a bounded duplicate cache and avoid applying the same accepted application operation twice. The application payload carries no authentication credential.

Run `python3 bridge/test_apx_data.py` from `kelly-page` to check wire compatibility, input bounds, CRCs and reply correlation. These checks use stored frames and make no network or radio calls.

## Bench downlink coding and request admission

The optional gateway configuration field `half_rate_radios` is an array of integer
radio IDs already present in `allowed_sites`. It defaults to an empty list. For a
listed radio negotiated to Kelly v2, the gateway sends IPv4 using standard SAP 04
unconfirmed PDUs: format 0x15, A/N clear, 12-byte data blocks, null sequence/fragment
fields and packet CRC32. This selects rate 1/2 coding rather than the confirmed
format's rate 3/4 coding. See [TIA-102.BAAA-A sections 6.6 and 7](https://qsl.net/kb9mwr/projects/dv/apco25/TIA-102-BAAA-A-Project_25-FDMA-Common_Air_Interface.pdf#page=41).

This is a downlink transport choice, not a KAPX wire-version change. It includes
control and transfer packets: leaving final END/control packets confirmed caused
additional retries and the smaller-batch fallback in the bench test. KAPX's existing
handshake/START/result receipts and SSTV's final CRC-checked ACK and missing-chunk
recovery still determine delivery. No CAI ACK is expected, no confirmed N(S) is
allocated and UDP submission is not reported as endpoint delivery. Each packet
still targets the radio's allowlisted repeater. Legacy v1, unlisted radios and
native TMS retain their existing encoding. The APX's own uplink mode is unchanged.

The Pi bridge allows normal competing HTTP requests to wait for its single
radio exchange slot. Admission is bounded to eight waiters and the configured
exchange timeout. Overflow or an expired queue wait can still return HTTP 409;
a queued request cannot transmit across a disconnect/reconnect generation.
The first HELLO waits up to a minute because a busy radio can delay USB packets
for tens of seconds. Later fallback offers and the first START receipt use
shorter waits. This avoids queuing expired offers during a normal radio delay.

Bench trials completed weather and image transfers with verified payload CRCs.
Gateway operators must validate their own radio, site and channel configuration
before enabling this transport. Native handset TMS access remains unverified.
