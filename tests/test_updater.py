# -*- coding: utf-8 -*-
"""Offline unit tests for the updater, settings and helper logic.

Run from the project root:
    python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import xboxDriveManager as xdm


class VersionAndAssetTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(xdm.parse_version("v1.4.2"), (1, 4, 2))
        self.assertEqual(xdm.parse_version("1.10"), (1, 10))
        self.assertEqual(xdm.parse_version("v2.0.0-beta"), (2, 0, 0))
        self.assertEqual(xdm.parse_version(""), (0,))

    def test_is_newer(self):
        self.assertTrue(xdm.is_newer("v1.5", "1.4"))
        self.assertTrue(xdm.is_newer("v1.4.1", "v1.4"))
        self.assertFalse(xdm.is_newer("v1.4", "1.4"))
        self.assertFalse(xdm.is_newer("v1.3.9", "1.4"))
        self.assertTrue(xdm.is_newer("v1.10", "1.9"))

    def test_pick_setup_asset_prefers_setup_exe(self):
        info = {"assets": [
            {"name": "notes.txt", "url": "http://x/notes.txt"},
            {"name": "XboxDriveManager-Setup-1.5.exe", "url": "http://x/setup.exe"},
            {"name": "other.exe", "url": "http://x/other.exe"},
        ]}
        self.assertEqual(xdm.pick_setup_asset(info)["name"], "XboxDriveManager-Setup-1.5.exe")

    def test_pick_setup_asset_fallback_and_none(self):
        self.assertEqual(
            xdm.pick_setup_asset({"assets": [{"name": "MySetup.exe", "url": "http://x/s.exe"}]})["name"],
            "MySetup.exe")
        self.assertIsNone(xdm.pick_setup_asset({"assets": [{"name": "readme.md", "url": "http://x/r"}]}))
        self.assertIsNone(xdm.pick_setup_asset({}))


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="xdm_test_")
        self.old = os.environ.get("XDM_DATA_DIR")
        os.environ["XDM_DATA_DIR"] = self.tmp.name
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if self.old is None:
            os.environ.pop("XDM_DATA_DIR", None)
        else:
            os.environ["XDM_DATA_DIR"] = self.old
        self.tmp.cleanup()

    def test_defaults_and_roundtrip(self):
        st = xdm.load_settings()
        self.assertTrue(st["auto_update_check"])
        self.assertFalse(st["about_shown"])
        st["auto_update_check"] = False
        st["about_shown"] = True
        self.assertTrue(xdm.save_settings(st))
        self.assertTrue((Path(self.tmp.name) / "settings.json").exists())
        loaded = xdm.load_settings()
        self.assertFalse(loaded["auto_update_check"])
        self.assertTrue(loaded["about_shown"])

    def test_corrupt_settings_falls_back(self):
        (Path(self.tmp.name) / "settings.json").write_text("{not json", encoding="utf-8")
        st = xdm.load_settings()
        self.assertEqual(st, xdm.DEFAULT_SETTINGS)


class FakeGitHubHandler(BaseHTTPRequestHandler):
    payload = b"FAKE-SETUP-BINARY-" + b"x" * 5000

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", ctype="application/json", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        port = self.server.server_address[1]
        if self.path == "/latest":
            data = {
                "tag_name": "v1.5",
                "name": "Xbox Drive Manager v1.5",
                "body": "Notes line 1\nNotes line 2",
                "html_url": f"http://127.0.0.1:{port}/release",
                "assets": [
                    {"name": "readme.txt", "browser_download_url": f"http://127.0.0.1:{port}/readme", "size": 3},
                    {"name": "XboxDriveManager-Setup-1.5.exe",
                     "browser_download_url": f"http://127.0.0.1:{port}/download/setup.exe",
                     "size": len(self.payload)},
                ],
            }
            self._send(200, json.dumps(data).encode("utf-8"))
        elif self.path == "/missing":
            self._send(404, b'{"message": "Not Found"}')
        elif self.path == "/download/setup.exe":
            self._send(200, self.payload, "application/octet-stream")
        elif self.path == "/bad":
            self._send(200, b"{}")
        else:
            self._send(404, b"{}")


class UpdateNetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeGitHubHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.old = os.environ.get("XDM_UPDATE_API")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        if self.old is None:
            os.environ.pop("XDM_UPDATE_API", None)
        else:
            os.environ["XDM_UPDATE_API"] = self.old

    def test_fetch_latest_release(self):
        os.environ["XDM_UPDATE_API"] = self.base + "/latest"
        info, err = xdm.fetch_latest_release(timeout=5)
        self.assertIsNone(err)
        self.assertEqual(info["tag"], "v1.5")
        self.assertEqual(info["name"], "Xbox Drive Manager v1.5")
        self.assertIn("Notes line 1", info["body"])
        self.assertTrue(info["html_url"].endswith("/release"))
        self.assertTrue(xdm.is_newer(info["tag"]))
        asset = xdm.pick_setup_asset(info)
        self.assertEqual(asset["name"], "XboxDriveManager-Setup-1.5.exe")
        self.assertEqual(asset["size"], len(FakeGitHubHandler.payload))

    def test_fetch_404_and_bad_response(self):
        os.environ["XDM_UPDATE_API"] = self.base + "/missing"
        self.assertEqual(xdm.fetch_latest_release(timeout=5), (None, "not_found"))
        os.environ["XDM_UPDATE_API"] = self.base + "/bad"
        self.assertEqual(xdm.fetch_latest_release(timeout=5), (None, "bad_response"))

    def test_download_update(self):
        with tempfile.TemporaryDirectory(prefix="xdm_dl_") as td:
            dest = Path(td) / "setup.exe"
            calls = []
            xdm.download_update(self.base + "/download/setup.exe", str(dest),
                                progress=lambda got, total: calls.append((got, total)))
            self.assertEqual(dest.read_bytes(), FakeGitHubHandler.payload)
            self.assertTrue(calls)
            self.assertEqual(calls[-1][0], len(FakeGitHubHandler.payload))
            self.assertEqual(calls[-1][1], len(FakeGitHubHandler.payload))

    def test_download_404_raises(self):
        with tempfile.TemporaryDirectory(prefix="xdm_dl_") as td:
            with self.assertRaises(Exception):
                xdm.download_update(self.base + "/nope", str(Path(td) / "x.exe"), timeout=5)


class LaunchUpdateTests(unittest.TestCase):
    def test_launch_setup_update_writes_helper_and_starts_it(self):
        with tempfile.TemporaryDirectory(prefix="xdm_launch_") as td:
            setup = Path(td) / "XboxDriveManager-Setup-1.5.exe"
            setup.write_bytes(b"stub")
            target = r"C:\Users\Public\Xbox Drive Manager.exe"
            with mock.patch.object(xdm.subprocess, "Popen") as popen:
                ok = xdm.launch_setup_update(str(setup), target)
            self.assertTrue(ok)
            popen.assert_called_once()
            args, kwargs = popen.call_args
            self.assertEqual(args[0][0].lower(), "cmd.exe")
            bat = Path(td) / "install_update.bat"
            self.assertTrue(bat.exists())
            text = bat.read_text(encoding="mbcs", errors="replace")
            self.assertIn("/SP- /SILENT /NORESTART /CLOSEAPPLICATIONS", text)
            self.assertIn(str(setup), text)
            self.assertIn(target, text)
            self.assertIn('start "" /wait', text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
