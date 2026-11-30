"""Inventory must associate a network interface with its actual USB parent."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import apx_usb_probe as probe


class UsbInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def put(self, path, value):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(value)

    def device(self, path="class/net/usb0/device", manufacturer="Motorola Solutions"):
        # A fixture nested below the same USB parent as Linux sysfs.
        self.put(path + "/idVendor", "1234")
        self.put(path + "/idProduct", "5678")
        self.put(path + "/manufacturer", manufacturer)
        self.put(path + "/product", "Bench device")

    def test_usb_interface_is_inventory_not_support_claim(self):
        self.device()
        self.put("class/net/usb0/operstate", "up")
        result = probe.interface_inventory(self.root)
        self.assertEqual(result[0]["interface"], "usb0")
        self.assertTrue(result[0]["motorola_descriptor_hint"])
        self.assertFalse(result[0]["apx_external_data_verified"])

    def test_wired_lan_without_usb_parent_is_excluded(self):
        self.put("class/net/eth0/device/vendor", "0x1234")
        self.assertEqual(probe.interface_inventory(self.root), [])

    def test_other_usb_ethernet_is_not_labelled_motorola(self):
        self.device(manufacturer="Unrelated USB Ethernet")
        result = probe.interface_inventory(self.root)
        self.assertEqual(len(result), 1)
        self.assertFalse(result[0]["motorola_descriptor_hint"])

    def test_usb_serial_number_is_never_included(self):
        self.device("bus/usb/devices/1-1")
        self.put("bus/usb/devices/1-1/serial", "PRIVATE-SERIAL")
        self.assertNotIn("PRIVATE-SERIAL", json.dumps(probe.usb_inventory(self.root)))

    def test_only_read_only_ip_commands_are_executed(self):
        self.device()
        done = subprocess.CompletedProcess([], 0, "[]", "")
        with patch.object(probe.subprocess, "run", return_value=done) as run:
            report = probe.collect(self.root)
        self.assertEqual(report["status"], "usb_network_observed")
        for call in run.call_args_list:
            argv = call.args[0]
            self.assertEqual(argv[:2], ["ip", "-j"])
            self.assertIn("show", argv)
            self.assertFalse(set(argv) & {"add", "replace", "delete", "set", "flush"})

    def test_missing_ip_tool_does_not_hide_usb_inventory(self):
        self.device()
        with patch.object(probe.subprocess, "run", side_effect=FileNotFoundError):
            report = probe.collect(self.root)
        self.assertEqual(len(report["usb_network_interfaces"]), 1)
        self.assertFalse(report["default_routes"]["ok"])


if __name__ == "__main__":
    unittest.main()
