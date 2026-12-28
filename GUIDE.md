# Xbox Drive Manager — Guide

Repair GPT, switch PC / Xbox mode, back up and restore Xbox external drives on Windows.

The same guide is available inside the app: **Guide** button in the header.

## Quick start

1. Plug the Xbox external drive into a USB port on this PC.
2. Start **Xbox Drive Manager** and click **Yes** on the UAC prompt. Raw disk access needs Administrator.
3. Select the drive in the **Drives** list. Only external USB drives are listed; internal disks are never shown.
4. Read the status banner:
   - **Ready for Xbox ✓** — the drive is ready for the console. Eject it safely and plug it into the Xbox.
   - **Ready in Windows ✓** — the drive is in PC mode and mounted in File Explorer (for example `J:`).
   - **Legacy Xbox GPT / Mixed** — click **Fix GPT (Normalize CRC)** first.
5. Run the action you need. Every write is backed up first.

## Drive modes

- **Xbox mode** (boot signature `99 CC`): the console recognizes the drive.
- **PC mode** (boot signature `55 AA`): Windows mounts the NTFS volume in Explorer so you can copy Xbox game packages.

Actions:

- **Switch to PC Mode (Windows)** safely dismounts the drive, writes `55 AA`, rescans the disk and mounts it in Windows.
- **Switch to Xbox Mode (Console)** writes `99 CC` (and normalizes the GPT if needed) so the console can use the drive again.

> Switching never erases data, but the drive only appears on one side at a time — switch back before using it on the other.

## Fix GPT (Normalize CRC)

Old Xbox firmware wrote the GPT partition-entry-array CRC over the whole 512-byte sector instead of `numEntries × entrySize` (128 bytes here). Windows rejects that GPT and shows **"GPT Protective Partition"** or RAW, and the console may not accept the drive.

**Fix GPT** recomputes the standard CRC in both the primary and backup GPT headers. Partition entries and NTFS data are not touched, and a backup is created first.

## Backup & restore

- **Backup Now** saves the drive's MBR and primary/backup GPT sectors (not game data) into the `Backups` folder.
  - Portable build: `Backups` next to the EXE.
  - Installed build: `%LOCALAPPDATA%\Loopayeh\XboxDriveManager\Backups`.
- **Restore Backup** writes a previously saved MBR/GPT back to the selected drive. Use it to undo a change or recover a damaged header.

> Keep the `Backups` folder. Never restore an old "original / legacy" backup onto a drive that is already working.

## Format Standard Xbox — ERASES ALL DATA

Runs `clean` → `convert gpt` → `create partition primary` → `format NTFS quick`, then writes disk signature `12 34 56 78` and boot signature `99 CC`.

Use it only for a new or empty drive that should become a standard Xbox drive. It asks you to type the drive serial to confirm.

> **If the console asks to format a drive that already contains your games, do NOT confirm.**

## Where files live

| What | Location |
| ---- | -------- |
| Settings (portable + installed) | `%LOCALAPPDATA%\Loopayeh\XboxDriveManager\settings.json` |
| Backups (installed build) | `%LOCALAPPDATA%\Loopayeh\XboxDriveManager\Backups` |
| Backups (portable build) | `Backups` folder next to `Xbox Drive Manager.exe` |
| Installed program (per-user Setup, folder build) | `%LOCALAPPDATA%\Programs\Xbox Drive Manager` |

The app never stores game data; game packages stay on the drive.

## Updating

- Click **Check updates** in the header. The app asks GitHub Releases for the latest release of `Loopayeh/xbox-drive-manager` and compares it with the installed version.
- When a newer release exists, the update dialog shows the release notes. **Download & install** downloads `XboxDriveManager-Setup-*.exe`, runs it silently, and reopens the app on the new version.
- The automatic startup check can be turned off in **About → Check for updates on startup**.

## Troubleshooting

- **"needs Administrator access"** — start the app from the EXE or its shortcut and click **Yes** on the UAC prompt.
- **Drive not listed** — only external USB drives are shown; check the USB cable/port and click **Refresh / Scan**.
- **"volume is still in use"** — close File Explorer windows and any app using the drive, then try again.
- **No drive letter after switching to PC mode** — click **Refresh / Scan**, or unplug and reconnect the drive.
- **Console shows "Format storage device"** — do not accept; switch the drive back to Xbox mode and run **Fix GPT** if needed.
- **Update check fails** — you are offline, or no GitHub release has been published yet.

## Credits

Built by **Loopayeh** with Python, Tkinter and PyInstaller.

Logo: our "L" mark with the Xbox sphere in its open corner. Xbox is a trademark of Microsoft Corporation; this is an unofficial community tool, not affiliated with Microsoft.
