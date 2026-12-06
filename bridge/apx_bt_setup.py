#!/usr/bin/env python3
"""Connect a Motorola APX radio to Kelly Page over Bluetooth (one-time setup on the Kelly Pi).

    sudo python3 /opt/kelly-page/bridge/apx_bt_setup.py --radio-id 1234567
    sudo python3 /opt/kelly-page/bridge/apx_bt_setup.py --radio-id 1234567 --mac 00:1B:44:11:3A:B7
    sudo python3 /opt/kelly-page/bridge/apx_bt_setup.py --status
    sudo python3 /opt/kelly-page/bridge/apx_bt_setup.py --remove

Before running: on the APX, turn Bluetooth on and make it discoverable (BT menu). When the radio
shows a passkey, check it matches the one printed here and accept it on the radio.

What it does (see APX-SETUP.md "Bluetooth instead of the USB lead"):
  1. finds the radio (a Bluetooth device named "APX ...") unless --mac is given;
  2. pairs AND brings the Bluetooth network (PAN) up in the same session -- an APX forgets a
     pairing whose first connection closes before PAN connects ("PIN or Key Missing");
  3. locks the link down: only the P25X gateway (--gateway) is routed through the radio --
     no default route, no DNS, no IPv6 -- so the Pi never sends background traffic over the air;
  4. writes /etc/kellypage/apx.json, which kelly_bridge.py reads at start, and restarts kelly-bridge;
  5. installs kelly-apx-pan.service, which brings the link back after the radio is switched off/on.
The radio's ID must also be approved on the P25X gateway by a P25X administrator.
Needs: BlueZ (bluetoothctl), NetworkManager (nmcli), root.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

PROFILE = 'kelly-apx-pan'
CONFIG = Path('/etc/kellypage/apx.json')
UNIT = Path('/etc/systemd/system/kelly-apx-pan.service')
GATEWAY = ''   # the P25X gateway's address: --gateway, or the default below
NAP_UUID = '00001116-0000-1000-8000-00805f9b34fb'
MAC_RE = re.compile(r'^(?:[0-9A-F]{2}:){5}[0-9A-F]{2}$')
ANSI = re.compile(r'\x1b\[[0-9;]*[A-Za-z]|\r')


def run(argv, check=True, timeout=30):
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(argv)}: {(done.stderr or done.stdout).strip()[:300]}")
    return done.stdout


def say(msg):
    print(msg, flush=True)


def dev_path(mac):
    return '/org/bluez/hci0/dev_' + mac.replace(':', '_')


def network_prop(mac, prop):
    try:
        out = run(['busctl', '--json=short', 'get-property', 'org.bluez', dev_path(mac), 'org.bluez.Network1', prop],
                  timeout=5)
        return json.loads(out).get('data')
    except (RuntimeError, ValueError, subprocess.SubprocessError):
        return None


def pan_up(mac):
    return network_prop(mac, 'Connected') is True


class Ctl:
    """bluetoothctl in interactive mode, so the pairing agent can answer the passkey prompt."""

    def __init__(self):
        self.proc = subprocess.Popen(['bluetoothctl'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            for part in ANSI.sub('\n', line).split('\n'):
                if part.strip():
                    self.lines.put(part.strip())

    def send(self, cmd):
        self.proc.stdin.write(cmd + '\n')
        self.proc.stdin.flush()

    def wait(self, patterns, timeout, on_line=None):
        """Return the first line matching any regex in patterns, or None after timeout."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                line = self.lines.get(timeout=max(0.05, end - time.monotonic()))
            except queue.Empty:
                break
            if on_line:
                on_line(line)
            for p in patterns:
                if re.search(p, line):
                    return line
        return None

    def close(self):
        try:
            self.send('quit')
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


def find_radio(ctl, seconds=30):
    say(f'Looking for the APX over Bluetooth for up to {seconds} s (radio must be discoverable)...')
    found = {}
    ctl.send('scan bredr')
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        line = ctl.wait([r'Device ([0-9A-F:]{17}) (.+)'], end - time.monotonic())
        if not line:
            break
        m = re.search(r'Device ([0-9A-F:]{17}) (.+)', line)
        if m and re.match(r'APX', m.group(2).strip(), re.I) and 'RSSI' not in m.group(2):
            found[m.group(1)] = m.group(2).strip()
            if len(found) == 1:
                end = min(end, time.monotonic() + 4)  # a moment longer, in case there are two radios
    ctl.send('scan off')
    if not found:
        raise SystemExit('No APX radio found. Turn its Bluetooth on, make it discoverable, and try again '
                         '(or give --mac).')
    if len(found) > 1:
        listing = '\n'.join(f'  {mac}  {name}' for mac, name in found.items())
        raise SystemExit(f'More than one APX found -- run again with --mac:\n{listing}')
    mac, name = next(iter(found.items()))
    say(f'Found {name} ({mac})')
    return mac


def ensure_profile(mac):
    """One NetworkManager profile for this radio, locked to the gateway route."""
    profiles = run(['nmcli', '-t', '-f', 'NAME,UUID,TYPE', 'con']).splitlines()
    for row in profiles:
        name, uuid, kind = (row.rsplit(':', 2) + ['', ''])[:3]
        if kind != 'bluetooth':
            continue
        addr = run(['nmcli', '-g', 'bluetooth.bdaddr', 'con', 'show', uuid], check=False).strip().replace('\\', '')
        if addr.upper() == mac and name != PROFILE:
            run(['nmcli', 'con', 'delete', uuid])  # NetworkManager's auto-made one routes everything via the radio
    if not run(['nmcli', '-t', '-f', 'NAME', 'con'], check=False).splitlines().count(PROFILE):
        run(['nmcli', 'con', 'add', 'type', 'bluetooth', 'con-name', PROFILE, 'bluetooth.bdaddr', mac,
             'bluetooth.type', 'panu'])
    run(['nmcli', 'con', 'mod', PROFILE, 'connection.autoconnect', 'no', 'bluetooth.type', 'panu',
         'ipv4.method', 'auto', 'ipv4.never-default', 'yes', 'ipv4.ignore-auto-dns', 'yes',
         'ipv4.ignore-auto-routes', 'yes', 'ipv4.routes', f'{GATEWAY}/32 192.168.132.1', 'ipv6.method', 'disabled'])


def bring_up(mac, attempts=3):
    for _ in range(attempts):
        if subprocess.run(['nmcli', 'con', 'up', PROFILE], capture_output=True, timeout=45).returncode == 0:
            time.sleep(2)
            if pan_up(mac):
                return True
        time.sleep(2)
    return False


def fix_route_to_dhcp_gateway(iface):
    """If this radio hands out something other than 192.168.132.1, point the gateway route at it."""
    opts = run(['nmcli', '-g', 'DHCP4.OPTION', 'dev', 'show', iface], check=False)
    m = re.search(r'routers = ([0-9.]+)', opts)
    if m and m.group(1) != '192.168.132.1':
        run(['nmcli', 'con', 'mod', PROFILE, 'ipv4.routes', f'{GATEWAY}/32 {m.group(1)}'])
        run(['nmcli', 'con', 'up', PROFILE], timeout=45)


def pair_and_connect(mac):
    ctl = Ctl()
    try:
        ctl.send('agent DisplayYesNo')
        ctl.send('default-agent')
        ctl.send('pairable on')
        time.sleep(1)
        if not mac:
            mac = find_radio(ctl)
        ensure_profile(mac)
        info = run(['bluetoothctl', 'info', mac], check=False)
        if 'Paired: yes' in info and bring_up(mac, attempts=1):
            say('Already paired; Bluetooth network is up.')
            return mac
        if 'Device ' in info:
            ctl.send(f'remove {mac}')  # a stale bond the radio no longer has would fail with "PIN or Key Missing"
            time.sleep(2)
            ctl.send('scan bredr')
            if not ctl.wait([re.escape(mac)], 20):
                raise SystemExit('The radio is not discoverable -- turn on discoverable in its BT menu and run again.')
            ctl.send('scan off')
        say('Pairing -- watch the radio and accept the pairing if it asks.')
        ctl.send(f'pair {mac}')

        def on_line(line):
            m = re.search(r'Confirm passkey (\d+)', line)
            if m:
                say(f'>>> Passkey {m.group(1)} -- check the radio shows the same number and accept it there. <<<')
                ctl.send('yes')
        result = ctl.wait([r'Pairing successful', r'Failed to pair', r'not available'], 60, on_line)
        if not result or 'successful' not in result:
            raise SystemExit(f'Pairing did not complete ({result or "timed out"}). Make the radio discoverable and '
                             'run again.')
        ctl.send(f'trust {mac}')
        # Straight away, in the same session -- otherwise the APX drops the new pairing.
        for _ in range(20):
            if mac in run(['nmcli', '-f', 'DEVICE', 'dev'], check=False).upper():
                break  # NetworkManager has noticed the newly paired radio
            time.sleep(0.5)
        if not bring_up(mac):
            raise SystemExit('Paired, but the Bluetooth network (PAN) did not come up. Check that the radio offers '
                             'data over Bluetooth, then run again.')
        say('Paired; Bluetooth network is up.')
        return mac
    finally:
        ctl.close()


def install_keeper():
    script = Path(__file__).resolve()
    UNIT.write_text(f"""[Unit]
Description=Kelly Page: keep the APX Bluetooth network up (apx_bt_setup.py)
After=bluetooth.target NetworkManager.service
Wants=bluetooth.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 {script} --keep-up
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
""")
    run(['systemctl', 'daemon-reload'])
    run(['systemctl', 'enable', '--now', UNIT.name])


def keep_up():
    """Every 30 s: if the radio's PAN is down, try once to bring it back (Bluetooth only, never RF)."""
    while True:
        try:
            cfg = json.loads(CONFIG.read_text())
            mac = cfg['bt_address']
            if not pan_up(mac):
                subprocess.run(['nmcli', 'con', 'up', PROFILE], capture_output=True, timeout=45)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
        time.sleep(30)


def status():
    try:
        cfg = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        say(f'Not set up ({CONFIG} missing).')
        return 1
    mac = cfg.get('bt_address', '')
    up = pan_up(mac) if mac else False
    say(json.dumps(cfg, indent=2))
    say(f"Bluetooth network: {'UP on ' + str(network_prop(mac, 'Interface')) if up else 'DOWN'}")
    route = run(['ip', 'route', 'get', cfg.get('gateway', GATEWAY)], check=False).strip()
    say(f'Route to gateway: {route}')
    return 0 if up else 2


def remove():
    subprocess.run(['systemctl', 'disable', '--now', UNIT.name], capture_output=True)
    UNIT.unlink(missing_ok=True)
    subprocess.run(['systemctl', 'daemon-reload'], capture_output=True)
    subprocess.run(['nmcli', 'con', 'delete', PROFILE], capture_output=True)
    CONFIG.unlink(missing_ok=True)
    subprocess.run(['systemctl', 'try-restart', 'kelly-bridge'], capture_output=True)
    say('APX Bluetooth removed (the radio stays paired; unpair it with bluetoothctl remove <mac> if wanted).')
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--radio-id', type=int, help="the APX's radio ID (as programmed in the radio)")
    p.add_argument('--mac', default='', help="the radio's Bluetooth address, if more than one APX is around")
    p.add_argument('--gateway', default='', help="the P25X gateway's address (from your P25X administrator)")
    p.add_argument('--status', action='store_true')
    p.add_argument('--remove', action='store_true')
    p.add_argument('--keep-up', action='store_true', help=argparse.SUPPRESS)
    p.add_argument('--no-restart', action='store_true', help="don't restart kelly-bridge afterwards")
    args = p.parse_args(argv)
    global GATEWAY
    GATEWAY = args.gateway or GATEWAY
    if args.keep_up:
        keep_up()
    if os.geteuid() != 0:
        raise SystemExit('Run with sudo.')
    if args.status:
        return status()
    if args.remove:
        return remove()
    if not args.radio_id or not 1 <= args.radio_id < 0xffffff:
        raise SystemExit('Give --radio-id (the APX\'s radio ID).')
    if not GATEWAY:
        raise SystemExit('Give --gateway (the P25X gateway\'s address, from your P25X administrator).')
    mac = args.mac.upper()
    if mac and not MAC_RE.match(mac):
        raise SystemExit('--mac must look like 00:1B:44:11:3A:B7')
    for tool in ('bluetoothctl', 'nmcli', 'busctl', 'ip'):
        if not shutil.which(tool):
            raise SystemExit(f'{tool} not found -- this needs BlueZ and NetworkManager.')
    if run(['systemctl', 'is-active', 'bluetooth'], check=False).strip() != 'active':
        raise SystemExit('The bluetooth service is not running.')

    mac = pair_and_connect(mac)
    iface = network_prop(mac, 'Interface') or 'bnep0'
    fix_route_to_dhcp_gateway(iface)
    addr = json.loads(run(['ip', '-j', '-4', 'addr', 'show', 'dev', iface]) or '[]')
    local = next((a['local'] for i in addr for a in i.get('addr_info', [])), '')
    if not local:
        raise SystemExit(f'{iface} has no IPv4 address from the radio.')
    route = run(['ip', 'route', 'get', GATEWAY], check=False)
    if f'dev {iface}' not in route:
        raise SystemExit(f'The gateway route does not use {iface}: {route.strip()}')
    defaults = run(['ip', '-4', 'route', 'show', 'default'], check=False)
    if f'dev {iface}' in defaults:
        raise SystemExit(f'A default route uses {iface} -- refusing (it would send Pi traffic over the air).')

    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    cfg = {'interface': iface, 'local_ip': local, 'gateway': GATEWAY, 'radio_id': args.radio_id,
           'bt_address': mac, 'transmit': True}
    CONFIG.write_text(json.dumps(cfg, indent=2) + '\n')
    os.chmod(CONFIG, 0o644)
    install_keeper()
    if not args.no_restart:
        subprocess.run(['systemctl', 'try-restart', 'kelly-bridge'], capture_output=True)
    say(f'\nDone: APX {args.radio_id} on {iface} ({local}), only {GATEWAY} routed through the radio.')
    say('Next: ask a P25X administrator to approve radio ID '
        f'{args.radio_id} for Kelly data. Then in Kelly: Admin > Connection > APX radio > Connect.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
