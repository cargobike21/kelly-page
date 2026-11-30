#!/usr/bin/env python3
"""Read-only Linux USB/network inventory for an APX bench trial (Python stdlib).

Does not open radio sockets/serial ports, send probes, acquire DHCP leases,
load drivers, change routes, restart Kelly or read credentials/USB serial numbers.
USB enumeration alone does not establish that external radio data works.
"""
from __future__ import annotations

import argparse
import datetime
import json
from pathlib import Path
import platform
import re
import subprocess
import sys


def read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()[:256]
    except OSError:
        return None


def usb_parent(path: Path) -> Path | None:
    path = path.resolve()
    for parent in (path, *path.parents):
        if (parent / "idVendor").is_file() and (parent / "idProduct").is_file():
            return parent
    return None


def usb_info(path: Path) -> dict:
    return {"bus_path": path.name, **{
        key: read(path / filename)
        for key, filename in (("vendor_id", "idVendor"), ("product_id", "idProduct"),
                              ("manufacturer", "manufacturer"), ("product", "product"))
    }}


def usb_inventory(sysfs: Path) -> list[dict]:
    return [usb_info(path) for path in sorted((sysfs / "bus/usb/devices").glob("*"))
            if (path / "idVendor").is_file() and (path / "idProduct").is_file()]


def interface_inventory(sysfs: Path) -> list[dict]:
    result = []
    for path in sorted((sysfs / "class/net").glob("*")):
        device = path / "device"
        parent = usb_parent(device) if device.exists() else None
        if parent is None:
            continue
        driver = device / "driver"
        info = usb_info(parent)
        identity = " ".join(info.get(k) or "" for k in ("manufacturer", "product"))
        hint = bool(re.search(r"motorola|\bapx\b", identity, re.I))
        result.append({"interface": path.name,
                       "driver": driver.resolve().name if driver.exists() else None,
                       "operstate": read(path / "operstate"), "carrier": read(path / "carrier"),
                       "usb": info, "motorola_descriptor_hint": hint,
                       "apx_external_data_verified": False})
    return result


def command_json(argv: list[str]) -> dict:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": type(exc).__name__}
    if done.returncode:
        return {"ok": False, "error": "command unavailable or permission denied",
                "exit_code": done.returncode}
    try:
        return {"ok": True, "data": json.loads(done.stdout)}
    except json.JSONDecodeError:
        return {"ok": False, "error": "unexpected non-JSON output"}


def collect(sysfs: Path = Path("/sys")) -> dict:
    interfaces = interface_inventory(sysfs)
    for interface in interfaces:
        name = interface["interface"]
        interface["addresses"] = command_json(["ip", "-j", "address", "show", "dev", name])
        interface["routes"] = command_json(["ip", "-j", "route", "show", "table", "all", "dev", name])
    return {
        "schema": 1, "captured_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "kernel": platform.release(), "machine": platform.machine(), "read_only": True,
        "usb_devices": usb_inventory(sysfs), "usb_network_interfaces": interfaces,
        "default_routes": command_json(["ip", "-j", "route", "show", "default"]),
        "status": "usb_network_observed" if interfaces else "no_usb_network_observed",
        "interpretation": "USB interfaces and descriptor hints are inventory only, not proof of APX model, RF registration, packet delivery or Kelly support.",
    }


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    if sys.platform != "linux":
        print("Run this inventory on the Linux Pi connected to the radio.", file=sys.stderr)
        return 2
    print(json.dumps(collect(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
