# -*- coding: utf-8 -*-
"""Packaging tests for the semi-closed source release build.

Checks that build-release.ps1 compiles Python bytecode with --optimize 2,
never adds raw .py sources as PyInstaller data, guards the shipped folder
against loose Python files, and that the installer does not ship sources.
Also covers the updater repository override env vars.

Run from the project root:
    python -m unittest discover -s tests -v
"""
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class BuildScriptPackagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = (ROOT / "build-release.ps1").read_text(encoding="utf-8")
        cls.iss = (ROOT / "installer.iss").read_text(encoding="utf-8")

    def test_pyinstaller_uses_optimize_2(self):
        self.assertRegex(self.script, r"'--optimize'\s*,\s*'2'")
        # No debug information flags and no Windows-unsafe --strip flag.
        self.assertNotRegex(self.script, r"'--debug'")
        self.assertNotRegex(self.script, r"'(-s|--strip)'")

    def test_no_raw_python_sources_in_pyinstaller_data(self):
        add_data_lines = [ln for ln in self.script.splitlines() if "'--add-data'" in ln]
        self.assertEqual(len(add_data_lines), 1, add_data_lines)
        self.assertIn("$assets + ';assets'", add_data_lines[0])
        for ln in add_data_lines:
            self.assertNotRegex(ln.lower(), r"\.py['\"]?\b")
        # No --add-data anywhere in the script may point at a .py file/folder.
        self.assertNotRegex(self.script, r"(?m)--add-data[^\n]*\.py\b")
        # Source script is passed as the analysis entry point, not as data.
        self.assertIn("$source", self.script)

    def test_build_guards_against_loose_python_sources(self):
        self.assertIn("function Assert-NoLoosePythonSources", self.script)
        self.assertRegex(self.script, r"Assert-NoLoosePythonSources\s+\$folderFull")
        self.assertIn(".pyw", self.script)

    def test_installer_ships_no_python_sources(self):
        files_section = self.iss.split("[Files]", 1)[1].split("[Icons]", 1)[0]
        sources = [ln.strip() for ln in files_section.splitlines() if ln.strip().lower().startswith("source:")]
        self.assertTrue(sources)
        for ln in sources:
            self.assertNotRegex(ln.lower(), r"\.pyw?\b")
        # The installer only packages the compiled folder build + docs.
        self.assertTrue(any("XboxDriveManager-{#AppVer}-Folder" in ln for ln in sources))

    def test_dev_launchers_are_not_in_installer(self):
        files_section = self.iss.split("[Files]", 1)[1].split("[Icons]", 1)[0]
        self.assertNotIn("launcher.ps1", files_section)
        self.assertNotIn("xboxDriveManager.py", files_section)
        self.assertNotIn(".bat", files_section)

    def test_built_folder_has_no_loose_sources_if_present(self):
        dist = ROOT / "dist"
        folders = sorted(dist.glob("XboxDriveManager-*-Folder")) if dist.is_dir() else []
        if not folders:
            self.skipTest("no folder build in dist/ (run build-release.ps1 first)")
        for folder in folders:
            loose = [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in (".py", ".pyw")]
            self.assertEqual(loose, [], f"loose Python sources in {folder}")


class UpdaterOverrideTests(unittest.TestCase):
    def _without_env(self, *names):
        saved = {n: os.environ.pop(n, None) for n in names}
        self.addCleanup(lambda: [os.environ.__setitem__(k, v) if v is not None else os.environ.pop(k, None) for k, v in saved.items()])

    def test_default_repo(self):
        self._without_env("XDM_UPDATE_REPO", "XDM_UPDATE_API")
        import xboxDriveManager as xdm
        self.assertEqual(xdm.update_repo(), "Loopayeh/xbox-drive-manager")
        self.assertEqual(xdm.update_api_url(),
                         "https://api.github.com/repos/Loopayeh/xbox-drive-manager/releases/latest")

    def test_env_overrides(self):
        self._without_env("XDM_UPDATE_REPO", "XDM_UPDATE_API")
        import xboxDriveManager as xdm
        with mock.patch.dict(os.environ, {"XDM_UPDATE_REPO": "Example/fork"}, clear=False):
            self.assertEqual(xdm.update_repo(), "Example/fork")
            self.assertEqual(xdm.update_api_url(),
                             "https://api.github.com/repos/Example/fork/releases/latest")
        with mock.patch.dict(os.environ, {"XDM_UPDATE_API": "http://127.0.0.1:9/latest"}, clear=False):
            self.assertEqual(xdm.update_api_url(), "http://127.0.0.1:9/latest")


if __name__ == "__main__":
    unittest.main(verbosity=2)
