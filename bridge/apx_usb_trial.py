#!/usr/bin/env python3
"""Experimental one-datagram APX USB data trial; not a Kelly radio backend.

Sends only with --send-once, bound to the specified USB interface/address.
An operator must arrange a matching gateway reply; no general echo service
or automatic retry is created. A timeout does not establish a radio fault.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import secrets
import socket
import subprocess
import time


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--interface', required=True)
    parser.add_argument('--local-ip', required=True, type=ipaddress.IPv4Address)
    parser.add_argument('--gateway', required=True, type=ipaddress.IPv4Address)
    parser.add_argument('--port', type=int, default=47025)
    parser.add_argument('--timeout', type=float, default=20)
    parser.add_argument('--send-once', action='store_true', required=True)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or not 1 <= args.timeout <= 30:
        parser.error('port must be 1024..65535 and timeout 1..30 seconds')
    if not args.interface or len(args.interface) > 15 or '\x00' in args.interface:
        parser.error('invalid interface name')
    local, gateway = str(args.local_ip), str(args.gateway)
    addresses = json.loads(subprocess.check_output(
        ['ip', '-j', 'address', 'show', 'dev', args.interface], text=True))
    if not any(a.get('local') == local for i in addresses for a in i.get('addr_info', [])):
        parser.error('local IP is not assigned to the selected interface')
    route = json.loads(subprocess.check_output(
        ['ip', '-j', 'route', 'get', gateway, 'from', local], text=True))
    if not route or route[0].get('dev') != args.interface:
        parser.error('gateway route does not use the selected interface; no packet sent')
    payload = ('KPAPX1:' + secrets.token_hex(8)).encode('ascii')
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, (args.interface + '\x00').encode())
        sock.bind((local, args.port))
        started = time.monotonic()
        sock.sendto(payload, (gateway, args.port))
        print(json.dumps({'event': 'sent_once', 'local_ip': local, 'gateway': gateway,
                          'port': args.port, 'payload': payload.decode(),
                          'note': 'Socket send is not proof of RF delivery.'}), flush=True)
        deadline = started + args.timeout
        while time.monotonic() < deadline:
            sock.settimeout(max(.01, deadline - time.monotonic()))
            try:
                received, peer = sock.recvfrom(512)
            except socket.timeout:
                break
            if peer == (gateway, args.port) and received == payload:
                print(json.dumps({'event': 'matching_reply', 'peer': peer,
                                  'elapsed_ms': round((time.monotonic() - started) * 1000)}), flush=True)
                return 0
        print(json.dumps({'event': 'no_matching_reply', 'timeout_seconds': args.timeout,
                          'note': 'Inspect Pi and gateway captures; no delivery claim.'}), flush=True)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
