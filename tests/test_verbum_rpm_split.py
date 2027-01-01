import configparser
import re
import unittest
from pathlib import Path


class RPMSplitTests(unittest.TestCase):
    def test_package_ownership(self):
        source = Path(__file__).resolve().parents[1]
        spec = (source / "package/verbum.spec").read_text()
        packages = {}
        current = None
        for line in spec.splitlines():
            if line.startswith("%files"):
                match = re.fullmatch(r"%files(?:\s+(-n)\s+(\S+)|\s+(\S+))?", line)
                self.assertIsNotNone(match, line)
                current = match.group(2) if match.group(1) else (
                    "verbum-" + match.group(3) if match.group(3) else "verbum")
                packages[current] = set()
            elif line.startswith("%changelog"):
                break
            elif current and line.startswith("%{"):
                self.assertNotIn(line, packages[current])
                packages[current].add(line)
        self.assertEqual(set(packages), {
            "verbum", "verbum-gui", "verbumd", "verbum-api", "verbum-core", "verbum-tools"
        })
        self.assertFalse(packages["verbum"])
        files = [item for package in packages.values() for item in package]
        self.assertEqual(len(files), len(set(files)))
        for module in (source / "verbum").glob("*.py"):
            entry = "%{python3_sitelib}/verbum/" + module.name
            self.assertIn(entry, files)
            self.assertIn("%{python3_sitelib}/verbum/__pycache__/" + module.stem + ".*.pyc", files)
        for unit in (source / "data/systemd").glob("*"):
            self.assertIn("%{_userunitdir}/" + unit.name, files)
        for name, modules in {
            "verbumd": ("daemon.py", "__main__.py"),
            "verbum-gui": ("gtk.py", "desktop.py"),
            "verbum-api": ("api.py",),
            "verbum-core": ("client.py", "core.py"),
        }.items():
            for module in modules:
                self.assertIn("%{python3_sitelib}/verbum/" + module, packages[name])
        self.assertIn("%{_bindir}/verbum", packages["verbumd"])
        self.assertIn("%{_bindir}/verbum-gui", packages["verbum-gui"])
        self.assertIn("%{_bindir}/verbum-api", packages["verbum-api"])
        self.assertIn("%{python3_sitelib}/verbum/openapi.json", packages["verbum-api"])

    def test_api_user_service_optional_login_start(self):
        source = Path(__file__).resolve().parents[1]
        unit = configparser.ConfigParser(interpolation=None)
        unit.read(source / "data/systemd/verbum-api.service")
        self.assertEqual(unit["Install"]["WantedBy"], "default.target")
        self.assertEqual(unit["Unit"]["Requires"], "verbumd.socket")
        self.assertEqual(unit["Unit"]["After"], "verbumd.socket")
        self.assertEqual(unit["Service"]["ExecStart"], "/usr/bin/verbum-api")
