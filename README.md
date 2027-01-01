# Xbox Drive Manager

**Xbox Drive Manager** is a small, safe Windows utility for external Xbox drives: it repairs the legacy Xbox GPT, switches the drive between **Xbox mode** (console) and **PC mode** (Windows Explorer), and backs up / restores the boot sectors before every change.

Includes a built-in guide and a per-user Windows Setup.

> [!WARNING]
> **Use with caution.** Xbox Drive Manager is much better and safer than older Xbox drive tools — it backs up MBR + GPT before every change and verifies each step — but it still edits raw disk structures. A wrong click, especially **Format Standard Xbox**, erases the drive permanently. Read the [Guide](GUIDE.md), keep backups and use it at your own risk.

![Xbox Drive Manager](docs/screenshot.png)

| Guide | About & Credits |
| ----- | --------------- |
| ![Guide](docs/screenshot-guide.png) | ![About](docs/screenshot-about.png) |

## Download

Get `XboxDriveManager-Setup-X.Y.Z.exe` from [Releases](../../releases).

- The **Setup** installs the **folder build** (EXE + `_internal`) per-user to `%LOCALAPPDATA%\Programs\Xbox Drive Manager` (no admin needed to install) — it opens fast because nothing is extracted on every launch. It adds a Start Menu entry and optional desktop shortcut, and includes an uninstaller.
- The app asks for **Administrator** (UAC) when it starts, because reading/writing raw disk sectors requires it.
- A portable **single-file** build is attached as `XboxDriveManager-<version>-portable.exe` (built as `Xbox Drive Manager.exe`) and works without installing. Each release also includes `SHA256SUMS-<version>.txt`; the updater looks for `XboxDriveManager-Setup-*.exe`.
- On first launch the **About** window opens (credits, support links and the update setting).

**Requirements:** Windows 10/11 x64. The EXE is self-contained — no Python install needed.

## Features

- **Shows only external USB drives** — internal and system disks are never listed or opened.
- **Full status check:** MBR boot signature (`99 CC` = Xbox, `55 AA` = PC), Xbox disk signature `12 34 56 78`, primary/backup GPT health, partition-entry-array CRC, NTFS and volume label.
- **Fix GPT (Normalize CRC):** fixes the legacy Xbox GPT quirk where the partition array CRC was computed over 512 bytes instead of `numEntries × entrySize` (128 bytes). NTFS data is never touched.
- **Switch to PC Mode:** safely dismounts volumes, changes the boot signature to `55 AA`, rescans the disk and mounts it in Windows Explorer.
- **Switch to Xbox Mode:** changes the boot signature to `99 CC` (and optionally normalizes the GPT) so the console accepts the drive again.
- **Backup Now / Restore Backup:** MBR + GPT sectors are backed up automatically before every change; restore any backup in one click.
- **Format Standard Xbox:** `clean` → `convert gpt` → `create partition primary` → `format NTFS quick`, then writes disk signature `12 34 56 78` and boot signature `99 CC`. **Erases all data**; requires typing the drive serial to confirm.
- **Guide, About & Credits, What's new** built into the app.
- **Update checker:** checks GitHub Releases, shows release notes, downloads the Setup, installs it silently and reopens the app. Auto-check on startup can be toggled in About.

## Safety rules

1. If the console shows **Format storage device**, NEVER confirm (unless you really want to format).
2. Do not switch modes while files are being copied or written to the drive; use Safely Remove first.
3. If you see "volume is still in use", close all Explorer windows/apps using that drive and retry.
4. Keep the `Backups` folder; use **Restore Backup** to return to a previous state.
5. Never restore an old "original / legacy" backup onto a drive that is already working.

Full instructions: [GUIDE.md](GUIDE.md) (also available in-app via **Guide**).

## Where data lives

| What | Location |
| ---- | -------- |
| Settings | `%LOCALAPPDATA%\Loopayeh\XboxDriveManager\settings.json` |
| Backups (installed build) | `%LOCALAPPDATA%\Loopayeh\XboxDriveManager\Backups` |
| Backups (portable build) | `Backups` next to `Xbox Drive Manager.exe` |
| Installed program | `%LOCALAPPDATA%\Programs\Xbox Drive Manager` |

## Updates & releases

- **Check updates** in the header calls the GitHub Releases API for `Loopayeh/xbox-drive-manager`.
- When a newer tag is found, the app shows the release notes; **Download & install** downloads `XboxDriveManager-Setup-*.exe` to a temp folder, runs it silently (`/SP- /SILENT /NORESTART /CLOSEAPPLICATIONS`) and relaunches the app when setup finishes.
- Publishing a release:
  1. Update `APP_VERSION` in `xboxDriveManager.py` and `CHANGELOG.md`.
  2. Run `.\build-release.ps1` (builds EXE + Setup).
  3. Create a GitHub release with tag `v<version>` (e.g. `v1.4`) and attach `dist\XboxDriveManager-Setup-<version>.exe`.
- The default update repository is `Loopayeh/xbox-drive-manager` (override for testing with `XDM_UPDATE_REPO` / `XDM_UPDATE_API`).

## Build from source

**Prerequisites:** Python 3.10+ (tested with 3.12), PyInstaller 6.x, Inno Setup 6.

```powershell
.\build-release.ps1                 # EXE + Setup installer
.\build-release.ps1 -SkipInstaller  # EXE only
```

Outputs:

- `dist\Xbox Drive Manager.exe` and a portable copy at `Xbox Drive Manager.exe` (single-file portable)
- `dist\XboxDriveManager-<version>-Folder\` — folder build (`Xbox Drive Manager.exe` + `_internal`), used by the Setup for fast startup
- `dist\XboxDriveManager-Setup-<version>.exe` (per-user installer that installs the folder build)

The version and Win32 version resource are generated from `APP_VERSION` in `xboxDriveManager.py`. Tests (offline, stdlib only):

```powershell
python -m unittest discover -s tests -v
```

## Semi-closed source

The source repository is private; only built release artifacts are published publicly. Shipped builds never contain the Python source:

- PyInstaller runs with `--optimize 2`, so docstrings and asserts are stripped from the bytecode packed inside the PYZ archive; no loose `.py` files are added as data (the only `--add-data` payload is `assets/`).
- `build-release.ps1` fails the build if any `.py` / `.pyw` file would end up in the folder build that the Setup ships.
- The installer only bundles the compiled folder build (`Xbox Drive Manager.exe` + `_internal`) plus docs; it does not include `xboxDriveManager.py`, `launcher.ps1` or the `.bat` launcher.
- The updater repository can be redirected for testing with `XDM_UPDATE_REPO` / `XDM_UPDATE_API` (default `Loopayeh/xbox-drive-manager`).

Honest limits: this is practical obfuscation, not DRM. PyInstaller bytecode can be extracted and decompiled by a determined reverse engineer (`--optimize 2` only removes docstrings and asserts), and the logo files under `assets/` are loose data because the app loads them at runtime.

## Repository layout

| Path | Purpose |
| ---- | ------- |
| `xboxDriveManager.py` | Application source (Tkinter, stdlib only) |
| `assets/` | Logo (SVG source, PNG sizes, multi-size ICO) |
| `installer.iss` | Inno Setup script (per-user Setup) |
| `build-release.ps1` | Builds EXE + Setup and prints SHA-256 hashes |
| `tests/` | Unit tests for updater, settings and helpers |
| `GUIDE.md` / `CHANGELOG.md` | User guide / release history (also in-app) |
| `docs/` | README screenshots |
| `launcher.ps1`, `Xbox Drive Manager.bat` | Portable/dev launcher (EXE first, Python fallback) |

## Credits & support

Built by **Loopayeh** with Python, Tkinter and PyInstaller.

Logo: our "L" mark with the Xbox sphere in its open corner. Xbox is a trademark of Microsoft Corporation; this is an unofficial community tool, not affiliated with Microsoft.

If you enjoy what I build and want to support my work:

- USDT (BEP-20): `0x839a30D52Ef7d2b53e818b9931efd7FE6F472e50`
- Links: <https://loopayeh.github.io/>
- Coffee: <https://coffeebede.com/loopayeh>

## License

[MIT](LICENSE) © 2026 Loopayeh
