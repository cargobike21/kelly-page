# Experimental APX data setup (USB lead or Bluetooth)

This is an opt-in integration for a Linux Pi and an APX6000, by USB data lead or Bluetooth (see the end of this file).
It does not replace the established Tait backend or expose the handset's native
TMS inbox. Individual gateway services need end-to-end acceptance before use.

The first APX6000 bench has completed a normal Kelly weather response, a 3.2 kB
WebP image and a 1 KiB file with matching saved-byte hashes. The preview uses
negotiated transport modes and limits client-originated packed transfers to 4 KiB;
larger transfers and remaining services still need acceptance tests.

1. Save the existing radio codeplug. Confirm the selected P25 channel, radio ID,
   conventional data profile and **Terminal Data** setting with your network
   administrator. The radio's normal data registration must work.
2. Connect the compatible USB lead, switch on the radio and run
   `python3 bridge/apx_usb_probe.py` on the Pi. Identify the actual USB interface,
   assigned computer address and radio gateway; do not guess another radio's
   addresses. The initial backend is restricted to the observed APX USB identity
   `0cad:1034` with Linux `rndis_host`.
3. Keep the Pi's normal default route and DNS on its ordinary uplink. Ask your
   administrator to configure a specific gateway host route through the radio.
   The backend checks the source address, interface and selected host route.
4. The P25 gateway must have the experimental application handler, an explicit
   radio/site allowlist and the required frame family enabled. This is not a
   generic Internet connection through the radio. The protocol port defaults to
   UDP 47025.
5. Run a separate preview bridge with explicit settings. These documentation
   addresses are examples, not a working radio configuration:

```sh
python3 bridge/kelly_bridge.py --bind 127.0.0.1 --port 8026 \
  --apx-interface usb0 --apx-local-ip 192.0.2.2 --apx-gateway 198.51.100.1 \
  --apx-radio-id 1234567 --apx-enable-tx
```

Binding a socket to the USB interface normally requires Linux `CAP_NET_RAW`.
Use a properly configured service with that capability; do not run an arbitrary
public-facing bridge as root. Keep a preview bound to loopback and use an SSH
tunnel for remote testing. For a wider bind, configure the bridge token and a
trusted HTTPS connection as described in [HTTPS setup](HTTPS.md).

6. Open Kelly from the configured bridge, then Admin → Connection → **APX USB
   data**. Enter its token if configured and click Connect. This sends a gateway
   handshake on the selected radio channel. Check that the confirmed radio ID is
   correct. Unsupported Tait controls stay unavailable.
7. Start with one small Kelly text frame or a weather request. The gateway's
   envelope receipt does not establish recipient delivery or a completed file
   transfer. Inspect the actual reply or received object. The APX lab page offers
   the same small-packet checks separately.

The bridge first offers version 2 and falls back to version 1 if the gateway does
not answer that offer. Version 2 negotiates compact weather requests separately.
Larger transfers use a receipt-protected START followed by batches of up to 448
bytes without an extra receipt for each batch. Their existing whole-transfer
checksum, completion acknowledgement and selective missing-chunk recovery remain
in use. Version 1 keeps individual frame receipts and its original pacing.

An updated Kelly browser can also explicitly request small weather replies during
the handshake. When both endpoints agree, an eligible full weather container of
up to 448 bytes travels in one correlated datagram, with its original compression
and CRC-32 intact. The Pi validates the complete object before acknowledging it.
Larger replies, older clients and replies that cannot be matched safely to their
request retain the existing SSTV transfer path. Handshake requests with an empty
body do not enable this feature; the browser must send `{"small_results":true}`.
The bridge does not send idle keepalives to maintain that negotiation.

The negotiated weather dictionary compresses known field names without removing
any forecast fields. The original body length and CRC-32 remain in the container.
The Pi restores standard KF encoding before passing it to the browser. The bench
sender targets at most 378 packed weather bytes (422 bytes with KAPX/UDP/IPv4);
the original container and reconstructed browser object remain limited to 448
bytes. If a result is not acknowledged, its original SSTV frames are restored
and sent through the existing transfer path.

The Pi owns uplink pacing; the gateway schedules downlink batches around voice.
Submission to the USB interface is not a delivery indication. An active exchange
refreshes the negotiated session. After two minutes idle, Kelly renews the
session when you next send a request. The first handshake waits up to a minute
because voice traffic can delay the radio's USB packets; press Connect once and
leave it waiting. A missing gateway reply still produces a visible failure.
Lost coverage, a disconnected USB cable or an expired session must produce a
visible failure rather than a false delivery indication. Do not enable repeated
large transfers until airtime, voice deferral and recovery have been measured.

Read [the frame protocol](APX-DATA-PROTOCOL.md) for the distinction between
transport receipts, native TMS and inner application acknowledgements.

## Bluetooth instead of the USB lead

The APX's Bluetooth **PAN** (NAP) profile carries the same Terminal Data path as the USB
lead. The radio is `192.168.132.1`, runs DHCP and hands the Pi `192.168.132.2`. The Pi's
source address goes over RF without NAT. Passed on a bench Pi on 6 December 2026 through the installed bridge.

**Setup, once per Pi:** turn Bluetooth on and discoverable on the APX, then run

    sudo python3 /opt/kelly-page/bridge/apx_bt_setup.py --radio-id <APX ID>

It finds the radio (`--mac` if there are two) and pairs, showing the passkey to check
and accept on the radio. In the same session it brings up the PAN under the
NetworkManager profile `kelly-apx-pan`, with only the gateway routed through the radio.
It writes `/etc/kellypage/apx.json`, which `kelly_bridge.py` reads when no `--apx-*`
options are given, then restarts `kelly-bridge`. It also installs
`kelly-apx-pan.service`, which reconnects the PAN every 30 s after the radio is switched
off and on. `--status` reports the link and route, and `--remove` undoes the setup.

**Gateway approval:** a P25X administrator runs `p25x_apx_approve.py add <APX ID>` on
the NUC. The radio is then allowed on any P25X repeater, and the running relay picks it
up within 10 s.

Things that bite:
- **Pair and connect in one session.** Bring PAN up in the same session as the pairing.
  If the first link closes before PAN connects, the radio forgets the pairing and later
  attempts fail with "PIN or Key Missing" (BlueZ: "Invalid exchange (52)"). The setup
  tool handles this. After one successful PAN session, reconnects work without
  re-pairing.
- **Never use the radio's default route.** The radio pushes one, and a host that uses it
  sends its background DNS and ping probes over the air. A Windows PC did this about 30
  times in 14 minutes. Never leave a Windows PC on the APX PAN.
- **Leave the DUN modem alone.** Opening the radio's Bluetooth DUN modem profile while
  PAN is in use drops the PAN link.
- **Readiness check.** With `bt_address` set, the bridge asks BlueZ (Network1) whether
  that radio's NAP link is connected on the configured interface. This replaces the USB
  identity check. The host-route and no-default-route checks still apply.
- **First-reply delay.** The APX can hold an uplink for anything from about 1 s to over
  a minute before it goes on air, and can be slow to acknowledge the gateway's reply.
  When an offer goes unanswered, the bridge falls back to a smaller protocol version.
