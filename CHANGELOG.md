# Changelog

## Unreleased

- **Semi-closed source hardening**: PyInstaller now builds with `--optimize 2` (docstrings/asserts stripped from bytecode), `build-release.ps1` guards the shipped folder build against loose `.py`/`.pyw` files, and `tests/test_packaging.py` covers the packaging rules. README documents the semi-closed source policy and its honest limits.

## v1.4 — 2026-12-29

- **Windows Setup installer** (`XboxDriveManager-Setup-1.4.exe`): per-user install of the **folder build** (`Xbox Drive Manager.exe` + `_internal`, fast startup; no admin needed to install), Start Menu entry, optional desktop shortcut, uninstaller; upgrades replace the previous version. A portable single-file EXE is still produced too.
- **In-app Guide** (also included as `GUIDE.md`).
- **About & Credits** dialog: support links, USDT (BEP-20) address, credits, and the "check for updates on startup" option.
- **What's new** dialog with release history.
- **Update checker** (GitHub Releases): manual **Check updates** button in the header, optional automatic check on startup, release notes dialog, download progress, silent Setup install and automatic relaunch.
- Settings saved to `%LOCALAPPDATA%\Loopayeh\XboxDriveManager\settings.json`.
- Installed build keeps backups in `%LOCALAPPDATA%\Loopayeh\XboxDriveManager\Backups`; portable build keeps them next to the EXE.
- GitHub-ready repository files: README, LICENSE, GUIDE, CHANGELOG, build script, tests, screenshot and FUNDING.

## v1.3 — 2026-12-29

- Final logo: our "L" mark with the Xbox sphere in its open corner (white rounded-square tile, monochrome).

## v1.2 — 2026-12-29

- Graphite UI shared with PKG Sender / Game Library.
- Standalone single-file EXE with Administrator manifest and Win32 version metadata.

## v1.0 — 2026-12-28

- Core tool: external Xbox drive detection, GPT CRC repair, Xbox / PC mode switching, backup & restore, standard Xbox format.
