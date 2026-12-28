#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Xbox Drive Manager (GUI) — safe tool for Xbox external drives on Windows.

What it does:
  * Lists only external USB drives (never internal/system disks).
  * Reads & validates MBR + GPT (primary and backup), detects the Xbox legacy
    GPT quirk where the partition-entry-array CRC was computed over 512 bytes
    instead of (numEntries * entrySize), and fixes it (reversible, with backup).
  * Switches the drive between Xbox mode (boot signature 99 CC) and PC mode
    (55 AA), safely dismounting volumes first, verifying writes, with backups.
  * One-click backup / restore of MBR + GPT sectors.
  * Optional standard Xbox format (DiskPart clean -> GPT -> NTFS + Xbox disk
    signature 12 34 56 78 + boot signature 99 CC), protected by strong
    confirmations. THIS ERASES ALL DATA.

Requires: Windows, Python 3.10+ with tkinter, Administrator privileges.
"""

import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
import zlib
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

# ----------------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------------
SECTOR = 512
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
FILE_SHARE_ALL = 0x3
INVALID_HANDLE = ctypes.c_void_p(-1).value

DISK_SIG_BYTES = bytes.fromhex("12345678")
BOOT_PC = b"\x55\xaa"
BOOT_XBOX = b"\x99\xcc"
BASIC_DATA_GUID = "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7"
MIN_XBOX_SIZE = 128 * 1024 * 1024 * 1024  # informational only

# When packaged with PyInstaller (sys.frozen) data files live next to the .exe;
# bundled assets (logo) live in the extraction dir _MEIPASS.
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
APP_TITLE = "Xbox Drive Manager"
APP_VERSION = "1.4"
APP_PUBLISHER = "Loopayeh"

# GitHub / support links (same accounts as our other projects)
UPDATE_REPO = "Loopayeh/xbox-drive-manager"
LINKS_URL = "https://loopayeh.github.io/"
SUPPORT_ADDR = "0x839a30D52Ef7D2b53e818b9931efd7FE6F472e50"
SUPPORT_URL = "https://link.trustwallet.com/send?coin=20000714&address=0x839a30D52Ef7D2b53e818b9931efd7FE6F472e50"
COFFEE_URL = "https://coffeebede.com/loopayeh"


def data_dir() -> Path:
    """Per-user data folder (settings.json, installed-build backups)."""
    override = os.environ.get("XDM_DATA_DIR")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Loopayeh" / "XboxDriveManager"


def settings_path() -> Path:
    return data_dir() / "settings.json"


def is_installed_build() -> bool:
    """True when running from an Inno Setup install (uninstaller next to exe)."""
    try:
        return (APP_DIR / "unins000.exe").exists()
    except Exception:
        return False


# Portable build: Backups sits next to the exe (e.g. G:\XBOX HDD\Backups).
# Installed build: runtime data lives in %LOCALAPPDATA%\Loopayeh\XboxDriveManager.
BACKUP_DIR = (data_dir() / "Backups") if is_installed_build() else (APP_DIR / "Backups")

# Graphite theme (shared with PKG Sender / Game Library)
G_BG = "#18181B"
G_HEADER = "#1C1C1F"
G_PANEL = "#1E1E21"
G_CARD = "#232326"
G_CARD2 = "#27272A"
G_LINE = "#2E2E34"
G_LINE2 = "#3A3A42"
G_TEXT = "#F4F4F5"
G_MUTED = "#A1A1AA"
G_DIM = "#71717A"
G_ACCENT = "#ECECEF"
G_ACCENT_HOVER = "#FFFFFF"
G_ACCENT_FG = "#141416"
G_GHOST = "#2B2B2F"
G_GHOST_HOVER = "#37373C"
G_SUCCESS = "#4FD1A1"
G_WARNING = "#E5B25C"
G_DANGER = "#F87171"
FONT = "Segoe UI"

CREATE_NO_WINDOW = 0x08000000

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateFileW.restype = ctypes.c_void_p
kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                                 wt.DWORD, wt.DWORD, ctypes.c_void_p]
kernel32.SetFilePointerEx.argtypes = [ctypes.c_void_p, ctypes.c_longlong,
                                      ctypes.POINTER(ctypes.c_longlong), wt.DWORD]
kernel32.SetFilePointerEx.restype = wt.BOOL
kernel32.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
                              ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
kernel32.ReadFile.restype = wt.BOOL
kernel32.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wt.DWORD,
                               ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
kernel32.WriteFile.restype = wt.BOOL
kernel32.FlushFileBuffers.argtypes = [ctypes.c_void_p]
kernel32.FlushFileBuffers.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.DeviceIoControl.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_void_p,
                                     wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                     ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
kernel32.DeviceIoControl.restype = wt.BOOL


class DriveError(Exception):
    pass


# ----------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def u64(b, o):
    return struct.unpack_from("<Q", b, o)[0]


def s8(b, o):
    return struct.unpack_from("<b", b, o)[0]


def p16(b, o, v):
    struct.pack_into("<H", b, o, v)


def p32(b, o, v):
    struct.pack_into("<I", b, o, v)


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def guid_str(b: bytes) -> str:
    if len(b) != 16 or b == b"\x00" * 16:
        return "-"
    try:
        return str(uuid.UUID(bytes_le=b)).upper()
    except Exception:
        return b.hex().upper()


def human_size(n) -> str:
    try:
        n = float(n)
    except Exception:
        return str(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024.0:
            if unit in ("B", "KB"):
                return f"{n:.0f} {unit}"
            return f"{n:.2f} {unit}"
        n /= 1024.0
    return f"{n:.2f} PB"


def mode_name(boot_sig: bytes) -> str:
    if boot_sig == BOOT_XBOX:
        return "XBOX"
    if boot_sig == BOOT_PC:
        return "PC"
    return "UNKNOWN"


WIN32_HINTS = {
    2: "Device not found (drive may be disconnected)",
    5: "Access denied — run this program as Administrator",
    21: "Device is not ready",
    32: "Drive is in use by another program (sharing/lock violation)",
    1117: "I/O error on device",
}


def win32_text(err: int) -> str:
    hint = WIN32_HINTS.get(err, "")
    return f"[Win32 {err}] {hint}".strip()


# ----------------------------------------------------------------------------
# Raw disk I/O
# ----------------------------------------------------------------------------
class RawDisk:
    """Read/write physical disk sectors via CreateFileW on \\\\.\\PhysicalDriveN."""

    def __init__(self, disk_number: int, writable: bool = False):
        self.disk_number = int(disk_number)
        self.writable = bool(writable)
        self.h = None
        access = GENERIC_READ | (GENERIC_WRITE if writable else 0)
        h = kernel32.CreateFileW(rf"\\.\PhysicalDrive{self.disk_number}",
                                 access, FILE_SHARE_ALL, None, OPEN_EXISTING, 0, None)
        if h is None or h == INVALID_HANDLE:
            err = ctypes.get_last_error()
            raise DriveError(f"Failed to open PhysicalDrive{self.disk_number}: {win32_text(err)}")
        self.h = h

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def close(self):
        if self.h is not None:
            try:
                kernel32.CloseHandle(self.h)
            except Exception:
                pass
            self.h = None

    def _seek(self, off: int):
        kernel32.SetFilePointerEx(self.h, int(off), None, 0)

    def read_at(self, off: int, n: int) -> bytes:
        self._seek(off)
        buf = ctypes.create_string_buffer(n)
        got = 0
        while got < n:
            nr = wt.DWORD(0)
            ok = kernel32.ReadFile(self.h, ctypes.byref(buf, got), n - got,
                                   ctypes.byref(nr), None)
            if not ok or nr.value == 0:
                err = ctypes.get_last_error()
                if got > 0:
                    break
                raise DriveError(f"Failed to read sector at offset {off}: {win32_text(err)}")
            got += nr.value
        return buf.raw[:got]

    def write_at(self, off: int, data: bytes):
        if not self.writable:
            raise DriveError("This handle is read-only")
        self._seek(off)
        nw = wt.DWORD(0)
        ok = kernel32.WriteFile(self.h, data, len(data), ctypes.byref(nw), None)
        if not ok or nw.value != len(data):
            err = ctypes.get_last_error()
            raise DriveError(f"Failed to write sector at offset {off}: {win32_text(err)}")

    def flush(self):
        if not kernel32.FlushFileBuffers(self.h):
            err = ctypes.get_last_error()
            raise DriveError(f"Flush failed: {win32_text(err)}")


# ----------------------------------------------------------------------------
# PowerShell helpers
# ----------------------------------------------------------------------------
def run_ps(script: str, timeout: int = 40) -> str:
    """Run a PowerShell script elevated-safe via -EncodedCommand and return stdout."""
    enc = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
            capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        raise DriveError("PowerShell timeout")
    out = r.stdout.decode("utf-8", "replace")
    if r.returncode != 0 and not out.strip():
        err = r.stderr.decode("utf-8", "replace")
        raise DriveError(f"PowerShell error: {err[:400]}")
    return out


PS_LIST_DISKS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$out = @()
foreach ($d in @(Get-Disk | Sort-Object Number)) {
    $parts = @()
    foreach ($p in @(Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue)) {
        $letter = ""
        if ($p.DriveLetter) { $letter = [string]$p.DriveLetter }
        $vol = $null
        if ($letter) { $vol = Get-Volume -DriveLetter $letter -ErrorAction SilentlyContinue }
        $fs = ""; $lbl = ""
        if ($vol) { $fs = [string]$vol.FileSystem; $lbl = [string]$vol.FileSystemLabel }
        $parts += [pscustomobject]@{
            PartitionNumber = [int]$p.PartitionNumber
            DriveLetter = $letter
            Offset = [int64]$p.Offset
            Size = [int64]$p.Size
            Type = [string]$p.Type
            GptType = [string]$p.GptType
            MbrType = [int]$p.MbrType
            FileSystem = $fs
            Label = $lbl
        }
    }
    $out += [pscustomobject]@{
        Number = [int]$d.Number
        FriendlyName = [string]$d.FriendlyName
        SerialNumber = ([string]$d.SerialNumber).Trim()
        Size = [int64]$d.Size
        BusType = [string]$d.BusType
        PartitionStyle = [string]$d.PartitionStyle
        OperationalStatus = [string]$d.OperationalStatus
        HealthStatus = [string]$d.HealthStatus
        IsBoot = [bool]$d.IsBoot
        IsSystem = [bool]$d.IsSystem
        IsReadOnly = [bool]$d.IsReadOnly
        Partitions = $parts
    }
}
$result = [pscustomobject]@{ Disks = $out }
ConvertTo-Json -InputObject $result -Depth 7 -Compress
"""


def list_all_disks():
    try:
        raw = run_ps(PS_LIST_DISKS, timeout=45).strip()
        if not raw:
            return []
        data = json.loads(raw)
    except Exception as ex:
        raise DriveError(f"Failed to get disk list: {ex}")
    disks = data.get("Disks") if isinstance(data, dict) else None
    if disks is None:
        return []
    if isinstance(disks, dict):
        disks = [disks]
    clean = []
    for d in disks:
        parts = d.get("Partitions") or []
        if isinstance(parts, dict):
            parts = [parts]
        d["Partitions"] = parts
        clean.append(d)
    return clean


def list_external_disks():
    """Only USB external disks that are not boot/system disks."""
    res = []
    for d in list_all_disks():
        if str(d.get("BusType", "")).upper() != "USB":
            continue
        if d.get("IsBoot") or d.get("IsSystem"):
            continue
        res.append(d)
    res.sort(key=lambda x: x.get("Number", 0))
    return res


def find_external_disk(serial: str):
    for d in list_external_disks():
        if (d.get("SerialNumber") or "").strip().upper() == (serial or "").strip().upper():
            return d
    return None


def update_disk(disk_number: int):
    try:
        run_ps(f"Update-Disk -Number {int(disk_number)} | Out-Null", timeout=30)
    except Exception:
        pass


PS_DISMOUNT_VOLUME = r"""
param([string]$Letter)
$ErrorActionPreference = "SilentlyContinue"
"""


def _ioctl_dismount_volume(letter: str) -> bool:
    r"""Try FSCTL_LOCK_VOLUME + FSCTL_DISMOUNT_VOLUME on \\.\X:."""
    h = kernel32.CreateFileW(rf"\\.\{letter}:", 0xC0000000, FILE_SHARE_ALL, None,
                             OPEN_EXISTING, 0, None)
    if h is None or h == INVALID_HANDLE:
        return False
    ok_all = False
    try:
        got = wt.DWORD(0)
        ok1 = kernel32.DeviceIoControl(h, 0x00090018, None, 0, None, 0, ctypes.byref(got), None)
        if ok1:
            ok2 = kernel32.DeviceIoControl(h, 0x00090020, None, 0, None, 0, ctypes.byref(got), None)
            ok_all = bool(ok2)
    finally:
        kernel32.CloseHandle(h)
    return ok_all


def dismount_disk_volumes(disk_number: int, log=None) -> list:
    """Dismount every mounted volume on the given disk. Raises DriveError if a volume stays in use."""
    ps = f"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$letters = @()
foreach ($p in @(Get-Partition -DiskNumber {int(disk_number)} -ErrorAction SilentlyContinue)) {{
    if ($p.DriveLetter) {{ $letters += [string]$p.DriveLetter }}
}}
$letters -join ","
"""
    out = run_ps(ps, timeout=30).strip()
    letters = [x.strip() for x in out.split(",") if x.strip()]
    done = []
    for letter in letters:
        try:
            subprocess.run(["mountvol.exe", f"{letter}:", "/p"],
                           capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)
        except Exception:
            pass
        time.sleep(0.35)
        if os.path.exists(f"{letter}:\\"):
            _ioctl_dismount_volume(letter)
            time.sleep(0.35)
        if os.path.exists(f"{letter}:\\"):
            raise DriveError(
                f"Volume {letter}: is still in use. Close all Explorer windows and programs that "
                f"have this drive open, then try again.")
        done.append(letter)
        if log:
            log(f"Volume {letter}: dismounted successfully.")
    return done


def try_assign_drive_letter(disk_number: int, log=None) -> str:
    """If the disk has a Basic partition without a drive letter, try to assign a free letter."""
    disks = list_all_disks()
    used = set()
    target = None
    for d in disks:
        for p in d.get("Partitions", []):
            if p.get("DriveLetter"):
                used.add(str(p["DriveLetter"]).upper())
        if int(d.get("Number", -1)) == int(disk_number):
            target = d
    if not target:
        return ""
    cand = None
    for p in target.get("Partitions", []):
        if str(p.get("Type", "")) == "Basic" and not p.get("DriveLetter"):
            cand = p
            break
    if not cand:
        return ""
    free = None
    for ch in "KLMNOPQRSTUVWXYZ":
        if ch not in used:
            free = ch
            break
    if not free:
        return ""
    try:
        run_ps(f"Set-Partition -DiskNumber {int(disk_number)} -PartitionNumber {int(cand['PartitionNumber'])} "
               f"-NewDriveLetter {free}", timeout=30)
        time.sleep(0.5)
        if log:
            log(f"Drive letter {free}: assigned to the partition.")
        return free
    except Exception as ex:
        if log:
            log(f"Assigning drive letter failed: {ex}")
        return ""


# ----------------------------------------------------------------------------
# GPT / MBR / NTFS parsing (read-only)
# ----------------------------------------------------------------------------
def parse_gpt_header(sec: bytes) -> dict:
    d = {"present": False, "sane": False, "header_crc_ok": False}
    if len(sec) < 92 or sec[:8] != b"EFI PART":
        return d
    d["present"] = True
    rev, hsz, hcrc, res, cur, alt, first, last = struct.unpack_from("<IIIIQQQQ", sec, 8)
    dguid = sec[56:72]
    elba, nent, esz, ecrc = struct.unpack_from("<QIII", sec, 72)
    d.update({
        "rev": rev, "hsize": hsz, "hcrc": hcrc, "cur": cur, "alt": alt,
        "first": first, "last": last, "dguid": guid_str(dguid),
        "elba": elba, "nent": nent, "esz": esz, "ecrc": ecrc,
    })
    sane = (hsz >= 92 and hsz <= len(sec) and 0 < nent <= 4096 and 128 <= esz <= 4096
            and esz % 8 == 0)
    d["sane"] = sane
    if sane:
        calc = crc32(sec[:16] + b"\x00\x00\x00\x00" + sec[20:hsz])
        d["hcrc_calc"] = calc
        d["header_crc_ok"] = (calc == hcrc)
    return d


def parse_gpt_entries(buf: bytes, nent: int, esz: int) -> list:
    parts = []
    for i in range(nent):
        e = buf[i * esz:(i + 1) * esz]
        if len(e) < 128:
            break
        if e[:16] == b"\x00" * 16:
            continue
        first, last, attrs = struct.unpack_from("<QQQ", e, 32)
        name = e[56:128].decode("utf-16le", "replace").rstrip("\x00")
        parts.append({
            "index": i,
            "type": guid_str(e[:16]),
            "unique": guid_str(e[16:32]),
            "first": first,
            "last": last,
            "attrs": attrs,
            "name": name,
            "size": max(0, (last - first + 1)) * SECTOR if last >= first else 0,
        })
    return parts


def apply_fixup(rec: bytes, bps: int = 512) -> bytes:
    if len(rec) < 8:
        return rec
    usa_off = u16(rec, 4)
    usa_cnt = u16(rec, 6)
    if usa_cnt < 1 or usa_off + usa_cnt * 2 > len(rec):
        return rec
    out = bytearray(rec)
    for i in range(1, usa_cnt):
        pos = i * bps - 2
        src = usa_off + 2 * i
        if pos + 2 <= len(out) and src + 2 <= len(rec):
            out[pos:pos + 2] = rec[src:src + 2]
    return bytes(out)


def ntfs_probe(rd: RawDisk, part_off: int) -> dict:
    info = {"found": False, "label": "", "ok": False}
    try:
        vbr = rd.read_at(part_off, 512)
        if len(vbr) < 512 or vbr[3:11] != b"NTFS    ":
            return info
        info["found"] = True
        info["vbr_lba"] = part_off // SECTOR
        bps = u16(vbr, 0x0B)
        spc = vbr[0x0D]
        total_sectors = u64(vbr, 0x28)
        mft_cluster = u64(vbr, 0x30)
        serial = u64(vbr, 0x48)
        cpm = s8(vbr, 0x40)
        if bps not in (512, 1024, 2048, 4096) or spc == 0 or spc > 128:
            info["label"] = ""
            return info
        cs = bps * spc
        rec_size = (1 << (-cpm)) if cpm < 0 else max(1, cpm) * cs
        if not (512 <= rec_size <= 65536):
            rec_size = 1024
        info.update({"bps": bps, "spc": spc, "total_sectors": total_sectors,
                     "serial": f"0x{serial:016X}", "cluster_size": cs,
                     "ntfs_end_sig": f"{vbr[510]:02X}{vbr[511]:02X}"})
        # Read MFT record 3 ($Volume) for the volume label
        mft_off = part_off + mft_cluster * cs
        rec = rd.read_at(mft_off + 3 * rec_size, rec_size)
        info["mft_ok"] = (len(rec) == rec_size and rec[:4] == b"FILE")
        if info["mft_ok"]:
            rec = apply_fixup(rec, bps)
            p = u16(rec, 20)
            while p + 24 <= len(rec):
                t = u32(rec, p)
                if t == 0xFFFFFFFF:
                    break
                ln = u32(rec, p + 4)
                if ln < 24 or p + ln > len(rec):
                    break
                if t == 0x60 and rec[p + 8] == 0:  # $VOLUME_NAME resident
                    vlen = u32(rec, p + 16)
                    voff = u16(rec, p + 20)
                    raw = rec[p + voff:p + voff + vlen]
                    info["label"] = raw.decode("utf-16le", "replace").rstrip("\x00")
                    break
                p += ln
            info["ok"] = True
        return info
    except Exception as ex:
        info["error"] = str(ex)[:200]
        return info


def inspect_drive(disk: dict) -> dict:
    """Read MBR/GPT/NTFS from disk (read-only) and return a state dict."""
    st = {
        "disk": disk,
        "error": None,
        "mbr": {},
        "gpt": {"state": "NONE", "fixable": False, "partitions": []},
        "ntfs": {"found": False, "label": ""},
        "windows": {},
        "overall": "ERROR",
    }
    # Windows-side volume info from the partition list
    win_letter = ""
    win_label = ""
    win_fs = ""
    for p in disk.get("Partitions", []):
        if p.get("DriveLetter"):
            win_letter = str(p["DriveLetter"]).upper()
            win_label = p.get("Label") or ""
            win_fs = p.get("FileSystem") or ""
            break
    st["windows"] = {"drive_letter": win_letter, "label": win_label,
                     "file_system": win_fs, "mounted": bool(win_letter)}

    total_bytes = int(disk.get("Size") or 0)
    total_sectors = total_bytes // SECTOR
    if total_sectors <= 0:
        st["error"] = "Invalid disk size"
        return st
    try:
        with RawDisk(disk["Number"], writable=False) as rd:
            mbr = rd.read_at(0, SECTOR)
            boot_sig = mbr[510:512]
            dsig = mbr[0x1B8:0x1BC]
            st["mbr"] = {
                "boot_sig": boot_sig,
                "boot_hex": f"{boot_sig[0]:02X} {boot_sig[1]:02X}",
                "mode": mode_name(boot_sig),
                "disk_sig": dsig,
                "disk_sig_hex": " ".join(f"{b:02X}" for b in dsig),
                "disk_sig_ok": dsig == DISK_SIG_BYTES,
                "type_ee": (mbr[0x1C2] == 0xEE),
            }
            # Primary GPT header
            p_sec = rd.read_at(SECTOR, SECTOR)
            ph = parse_gpt_header(p_sec)
            g = st["gpt"]
            g["present"] = ph.get("present", False)
            g["backup_header_lba"] = total_sectors - 1
            if not ph.get("present"):
                g["state"] = "NONE"
                st["overall"] = "GPT_INVALID" if st["mbr"]["disk_sig_ok"] else "NOT_XBOX"
                return st
            g["primary_valid"] = bool(ph.get("sane") and ph.get("header_crc_ok") and ph.get("cur") == 1)
            g["primary_header_crc_ok"] = bool(ph.get("header_crc_ok"))
            g["disk_guid"] = ph.get("dguid", "-")
            g["first_usable"] = ph.get("first")
            g["last_usable"] = ph.get("last")
            g["num_entries"] = ph.get("nent")
            g["entry_size"] = ph.get("esz")
            g["entries_lba"] = ph.get("elba")
            g["stored_ecrc_primary"] = ph.get("ecrc")
            g["header_crc_primary"] = ph.get("hcrc")

            p_kind = "invalid"
            p_entries = b""
            p_spec = p_legacy = None
            if ph.get("sane"):
                elba, nent, esz = ph["elba"], ph["nent"], ph["esz"]
                need = nent * esz
                need_round = ((need + SECTOR - 1) // SECTOR) * SECTOR
                if 0 < elba and (elba * SECTOR + need_round) <= total_bytes:
                    p_entries = rd.read_at(elba * SECTOR, need_round)
                    if len(p_entries) == need_round:
                        p_spec = crc32(p_entries[:need])
                        p_legacy = crc32(p_entries[:need_round])
                        g["spec_crc"] = p_spec
                        g["legacy_crc"] = p_legacy
                        if ph["ecrc"] == p_spec:
                            p_kind = "standard"
                        elif ph["ecrc"] == p_legacy:
                            p_kind = "legacy"
            g["primary_entries_crc"] = p_kind

            # Backup GPT header
            alt = ph.get("alt") if ph.get("sane") else None
            if not (isinstance(alt, int) and 0 < alt < total_sectors):
                alt = total_sectors - 1
            b_sec = rd.read_at(alt * SECTOR, SECTOR)
            bh = parse_gpt_header(b_sec)
            g["backup_header_lba"] = alt
            g["backup_header_crc_ok"] = bool(bh.get("header_crc_ok"))
            backup_ok = bool(bh.get("present") and bh.get("sane") and bh.get("header_crc_ok")
                             and bh.get("cur") == alt and bh.get("alt") == 1)
            g["backup_valid"] = backup_ok
            g["stored_ecrc_backup"] = bh.get("ecrc")
            b_kind = "invalid"
            b_entries = b""
            entries_match = False
            b_spec = b_legacy = None
            if bh.get("sane"):
                belba, bnent, besz = bh["elba"], bh["nent"], bh["esz"]
                bneed = bnent * besz
                bneed_round = ((bneed + SECTOR - 1) // SECTOR) * SECTOR
                g["backup_entries_lba"] = belba
                if 0 < belba and (belba * SECTOR + bneed_round) <= total_bytes:
                    b_entries = rd.read_at(belba * SECTOR, bneed_round)
                    if len(b_entries) == bneed_round:
                        b_spec = crc32(b_entries[:bneed])
                        b_legacy = crc32(b_entries[:bneed_round])
                        if bh["ecrc"] == b_spec:
                            b_kind = "standard"
                        elif bh["ecrc"] == b_legacy:
                            b_kind = "legacy"
                if (ph.get("sane") and ph["nent"] == bh["nent"] and ph["esz"] == bh["esz"]
                        and len(p_entries) >= need and len(b_entries) >= bneed):
                    entries_match = (p_entries[:need] == b_entries[:bneed])
            g["backup_entries_crc"] = b_kind
            g["entries_match"] = entries_match

            parts = parse_gpt_entries(p_entries if ph.get("sane") else b"",
                                      ph.get("nent", 0) if ph.get("sane") else 0,
                                      ph.get("esz", 0) if ph.get("sane") else 0)
            g["partitions"] = parts

            if (g["primary_valid"] and backup_ok and entries_match
                    and p_kind in ("standard", "legacy") and b_kind in ("standard", "legacy")):
                if p_kind == "standard" and b_kind == "standard":
                    g["state"] = "STANDARD"
                elif p_kind == "legacy" and b_kind == "legacy":
                    g["state"] = "LEGACY"
                else:
                    g["state"] = "MIXED"
                g["fixable"] = g["state"] in ("LEGACY", "MIXED")
            else:
                g["state"] = "INVALID"
                g["fixable"] = False

            # NTFS probe on first Basic Data / first partition
            part0 = None
            for p in parts:
                if p["type"] == BASIC_DATA_GUID:
                    part0 = p
                    break
            if part0 is None and parts:
                part0 = parts[0]
            if part0 and part0["first"] > 0 and part0["first"] * SECTOR < total_bytes:
                st["ntfs"] = ntfs_probe(rd, part0["first"] * SECTOR)
                st["ntfs"]["part_first_lba"] = part0["first"]
                st["ntfs"]["part_size"] = part0["size"]

            # Overall state
            if not st["mbr"]["disk_sig_ok"]:
                st["overall"] = "NOT_XBOX"
            elif g["state"] in ("LEGACY", "MIXED"):
                st["overall"] = "NEEDS_GPT_FIX"
            elif g["state"] == "INVALID":
                st["overall"] = "GPT_INVALID"
            elif g["state"] == "STANDARD":
                m = st["mbr"]["mode"]
                if m == "XBOX":
                    st["overall"] = "XBOX_READY"
                elif m == "PC":
                    st["overall"] = "PC_READY" if win_letter else "PC_NOT_MOUNTED"
                else:
                    st["overall"] = "UNKNOWN_MODE"
            return st
    except Exception as ex:
        st["error"] = str(ex)
        st["overall"] = "ERROR"
        return st


# ----------------------------------------------------------------------------
# Backups
# ----------------------------------------------------------------------------
def create_backup(disk: dict, reason: str, state: dict = None) -> str:
    """Save MBR + GPT sectors (and NTFS VBR) to Backups/<timestamp>_<serial>_<reason>/"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    serial = re.sub(r"[^A-Za-z0-9._-]+", "_", (disk.get("SerialNumber") or "unknown").strip()) or "unknown"
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    rs = re.sub(r"[^A-Za-z0-9._-]+", "_", reason)[:40]
    folder = BACKUP_DIR / f"{ts}_{serial}_{rs}"
    n = 1
    while folder.exists():
        n += 1
        folder = BACKUP_DIR / f"{ts}_{serial}_{rs}_{n}"
    total_sectors = int(disk.get("Size") or 0) // SECTOR
    lbas = {0, 1, 2, 3, 4, total_sectors - 2, total_sectors - 1}
    if state:
        g = state.get("gpt") or {}
        for key in ("entries_lba", "backup_entries_lba", "backup_header_lba"):
            v = g.get(key)
            if isinstance(v, int) and 0 <= v < total_sectors:
                lbas.add(v)
    lbas = sorted(x for x in lbas if 0 <= x < total_sectors)
    folder.mkdir(parents=True, exist_ok=False)
    sectors_meta = []
    try:
        with RawDisk(disk["Number"], writable=False) as rd:
            for lba in lbas:
                data = rd.read_at(lba * SECTOR, SECTOR)
                if len(data) != SECTOR:
                    raise DriveError(f"Backup read of sector {lba} was incomplete")
                fn = f"lba_{lba:010d}.bin"
                (folder / fn).write_bytes(data)
                sectors_meta.append({"lba": lba, "file": fn})
        meta = {
            "app": APP_TITLE,
            "version": APP_VERSION,
            "created": datetime.now().isoformat(timespec="seconds"),
            "reason": reason,
            "disk_number": disk.get("Number"),
            "model": disk.get("FriendlyName"),
            "serial": (disk.get("SerialNumber") or "").strip(),
            "size": disk.get("Size"),
            "sectors": sectors_meta,
            "mbr_boot_sig": (state or {}).get("mbr", {}).get("boot_hex"),
            "gpt_state": (state or {}).get("gpt", {}).get("state"),
            "ntfs_label": (state or {}).get("ntfs", {}).get("label"),
        }
        (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(folder)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def list_backups():
    items = []
    if not BACKUP_DIR.exists():
        return items
    for d in sorted(BACKUP_DIR.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        meta_p = d / "meta.json"
        if not meta_p.exists():
            continue
        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8-sig"))
            items.append({"folder": str(d), "name": d.name, "meta": meta})
        except Exception:
            continue
    return items


# ----------------------------------------------------------------------------
# Write operations
# ----------------------------------------------------------------------------
def require_external(serial: str):
    disk = find_external_disk(serial)
    if not disk:
        raise DriveError("External drive with this serial was not found. Make sure it is connected via USB and click Refresh.")
    return disk


def rebuild_gpt_header(sec: bytes, new_ecrc: int) -> bytes:
    b = bytearray(sec)
    hsz = u32(b, 12)
    if hsz < 92 or hsz > len(b):
        raise DriveError("Invalid GPT header size")
    p32(b, 88, new_ecrc)
    p32(b, 16, 0)
    hc = crc32(bytes(b[:hsz]))
    p32(b, 16, hc)
    return bytes(b)


def write_gpt_crc_fix(rd: RawDisk, state: dict):
    """Rewrite primary & backup GPT headers with spec CRC (entries unchanged)."""
    g = state["gpt"]
    total_sectors = int(state["disk"]["Size"]) // SECTOR
    p_sec = rd.read_at(SECTOR, SECTOR)
    ph = parse_gpt_header(p_sec)
    if not (ph.get("present") and ph.get("sane") and ph.get("header_crc_ok") and ph.get("cur") == 1):
        raise DriveError("Primary GPT header is not valid; automatic repair is not possible")
    bh_lba = g.get("backup_header_lba") or (total_sectors - 1)
    b_sec = rd.read_at(bh_lba * SECTOR, SECTOR)
    bh = parse_gpt_header(b_sec)
    if not (bh.get("present") and bh.get("sane") and bh.get("header_crc_ok")):
        raise DriveError("Backup GPT header is not valid; automatic repair is not possible")
    if ph["nent"] != bh["nent"] or ph["esz"] != bh["esz"]:
        raise DriveError("Primary and backup GPT entry count/size do not match")
    nent, esz = ph["nent"], ph["esz"]
    need = nent * esz
    need_round = ((need + SECTOR - 1) // SECTOR) * SECTOR
    if not (0 < ph["elba"] and ph["elba"] * SECTOR + need_round <= total_sectors * SECTOR):
        raise DriveError("Primary partition entry array LBA is invalid")
    if not (0 < bh["elba"] and bh["elba"] * SECTOR + need_round <= total_sectors * SECTOR):
        raise DriveError("Backup partition entry array LBA is invalid")
    p_entries = rd.read_at(ph["elba"] * SECTOR, need_round)
    b_entries = rd.read_at(bh["elba"] * SECTOR, need_round)
    if p_entries[:need] != b_entries[:need]:
        raise DriveError("Primary and backup partition entry arrays differ; automatic repair is not safe")
    spec_crc = crc32(p_entries[:need])
    legacy_crc = crc32(p_entries[:need_round])
    for label, hdr in (("primary", ph), ("backup", bh)):
        if hdr["ecrc"] not in (spec_crc, legacy_crc):
            raise DriveError(f"Stored CRC in {label} GPT header does not match the partition entry array")
    np = rebuild_gpt_header(p_sec, spec_crc)
    nb = rebuild_gpt_header(b_sec, spec_crc)
    # write backup first, then primary (per UEFI recommendation)
    rd.write_at(bh_lba * SECTOR, nb)
    rd.write_at(SECTOR, np)
    rd.flush()


def write_boot_signature(rd: RawDisk, target_mode: str) -> bytes:
    mbr = rd.read_at(0, SECTOR)
    if len(mbr) != SECTOR:
        raise DriveError("Failed to read MBR")
    if mbr[0x1B8:0x1BC] != DISK_SIG_BYTES:
        raise DriveError("Disk signature is not 12 34 56 78; this tool only works with Xbox-signature drives")
    target = BOOT_PC if target_mode == "PC" else BOOT_XBOX
    m2 = bytearray(mbr)
    m2[510:512] = target
    rd.write_at(0, bytes(m2))
    rd.flush()
    # verify
    chk = rd.read_at(0, SECTOR)
    if chk[510:512] != target:
        raise DriveError("Boot signature write could not be verified")
    return bytes(m2)


def action_fix_gpt(serial: str, log) -> str:
    disk = require_external(serial)
    st = inspect_drive(disk)
    if st.get("error"):
        raise DriveError(st["error"])
    g = st["gpt"]
    if g["state"] == "STANDARD":
        return "GPT on this drive is already standard; no repair needed."
    if not g.get("fixable"):
        raise DriveError("GPT on this drive cannot be repaired automatically (primary/backup header or entry arrays are inconsistent).")
    log("Backing up MBR and GPT before repair...")
    backup = create_backup(disk, "fix_gpt_crc", st)
    log(f"Backup saved: {backup}")
    log("Dismounting volumes...")
    dismount_disk_volumes(disk["Number"], log)
    with RawDisk(disk["Number"], writable=True) as rd:
        write_gpt_crc_fix(rd, st)
        log("Primary and backup GPT headers normalized (partition entry array CRC over 128-byte entry).")
    update_disk(disk["Number"])
    time.sleep(0.4)
    st2 = inspect_drive(require_external(serial))
    if st2["gpt"]["state"] != "STANDARD":
        raise DriveError("After repair, GPT was still not detected as standard; check the drive state.")
    return ("GPT repair completed successfully.\n"
            "Partition entry array CRC is now standard (128-byte entry) and both primary and backup headers were updated.\n"
            "NTFS data was not touched.\n"
            f"Backup: {backup}")


def action_switch_mode(serial: str, target_mode: str, fix_gpt: bool, log) -> str:
    disk = require_external(serial)
    st = inspect_drive(disk)
    if st.get("error"):
        raise DriveError(st["error"])
    if not st["mbr"].get("disk_sig_ok"):
        raise DriveError("This drive does not have the Xbox disk signature (12 34 56 78); this tool only works with Xbox-signature drives.")
    gstate = st["gpt"]["state"]
    if gstate in ("INVALID", "NONE"):
        raise DriveError("The GPT is not valid. Restore a backup first or format the drive.")
    if target_mode == "PC" and gstate in ("LEGACY", "MIXED") and not fix_gpt:
        raise DriveError("This drive's GPT is non-standard and Windows cannot read it; GPT must be fixed for PC mode.")
    do_fix = bool(fix_gpt and gstate in ("LEGACY", "MIXED"))
    if do_fix and not st["gpt"].get("fixable"):
        raise DriveError("GPT cannot be repaired automatically.")
    log("Backing up MBR and GPT...")
    backup = create_backup(disk, f"switch_to_{target_mode}" + ("_fixgpt" if do_fix else ""), st)
    log(f"Backup saved: {backup}")
    log("Dismounting drive volumes...")
    dismount_disk_volumes(disk["Number"], log)
    with RawDisk(disk["Number"], writable=True) as rd:
        if do_fix:
            write_gpt_crc_fix(rd, st)
            log("GPT normalized (partition entry array CRC over 128 bytes).")
        write_boot_signature(rd, target_mode)
        if target_mode == "PC":
            log("MBR boot signature changed to 55 AA (PC mode).")
        else:
            log("MBR boot signature changed to 99 CC (Xbox mode).")
    update_disk(disk["Number"])
    time.sleep(1.2)
    if target_mode == "PC":
        disk2 = require_external(serial)
        st2 = inspect_drive(disk2)
        if st2["gpt"]["state"] == "STANDARD" and not st2["windows"].get("mounted"):
            try_assign_drive_letter(disk2["Number"], log)
            update_disk(disk2["Number"])
            time.sleep(0.8)
        disk3 = require_external(serial)
        st3 = inspect_drive(disk3)
        letter = st3["windows"].get("drive_letter")
        if letter:
            lbl = st3["ntfs"].get("label") or st3["windows"].get("label") or ""
            msg = (f"Drive is now in PC mode and mounted in Windows.\n"
                   f"Drive: {letter}:  ({lbl})\n"
                   f"You can now browse the files in Explorer and back them up.\n"
                   f"Sector backup: {backup}")
        else:
            msg = ("Drive is now in PC mode, but it has not received a drive letter yet.\n"
                   "Wait a moment and click Refresh; if it still does not appear, assign a drive letter in Disk Management.\n"
                   f"Sector backup: {backup}")
        return msg
    else:
        return ("Drive is now in Xbox mode.\n"
                "Disconnect it from the PC now and plug it into the console.\n"
                "If the console asks to format, NEVER confirm.\n"
                + ("GPT was normalized too." if do_fix else "Note: GPT is still the legacy variant.") + "\n"
                f"Sector backup: {backup}")


def scorex_crc_fix_needed(st: dict) -> bool:
    return bool(st and st.get("gpt", {}).get("state") in ("LEGACY", "MIXED"))


def action_format_xbox(serial: str, log) -> str:
    disk = require_external(serial)
    if disk.get("IsBoot") or disk.get("IsSystem"):
        raise DriveError("This is the system disk and cannot be formatted.")
    # backup before format (if readable)
    try:
        st0 = inspect_drive(disk)
        if not st0.get("error"):
            bkp = create_backup(disk, "before_format_xbox", st0)
            log(f"Pre-format backup: {bkp}")
    except Exception as ex:
        log(f"Pre-format backup failed (continuing anyway): {ex}")
    log("Dismounting existing volumes...")
    try:
        dismount_disk_volumes(disk["Number"], log)
    except Exception as ex:
        log(f"Initial dismount: {ex}")
    dp_script = (f"select disk {disk['Number']}\r\n"
                 "clean\r\n"
                 "convert gpt\r\n"
                 "create partition primary\r\n"
                 "format fs=ntfs quick\r\n"
                 "assign\r\n"
                 "exit\r\n")
    log("Running DiskPart: clean -> convert gpt -> create partition -> format NTFS quick...")
    try:
        r = subprocess.run(["diskpart.exe"], input=dp_script, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=300,
                           creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise DriveError("DiskPart timed out.")
    dp_out = (r.stdout or "") + "\n" + (r.stderr or "")
    low = dp_out.lower()
    bad_markers = ("diskpart has encountered an error", "an error occurred", "virtual disk service error",
                   "there is no partition", "failed to")
    if any(m in low for m in bad_markers):
        tail = "\n".join([ln for ln in dp_out.splitlines() if ln.strip()][-12:])
        raise DriveError("DiskPart reported an error:\n" + tail)
    time.sleep(1.2)
    disk = require_external(serial)
    # Dismount the newly created/assigned volume(s)
    try:
        dismount_disk_volumes(disk["Number"], log)
    except Exception as ex:
        raise DriveError(f"The new volume is still in use: {ex}")
    with RawDisk(disk["Number"], writable=True) as rd:
        mbr = rd.read_at(0, SECTOR)
        if len(mbr) != SECTOR:
            raise DriveError("Failed to read MBR after format")
        m2 = bytearray(mbr)
        m2[0x1B8:0x1BC] = DISK_SIG_BYTES
        m2[0x1FE:0x200] = BOOT_XBOX
        rd.write_at(0, bytes(m2))
        rd.flush()
        log("Xbox disk signature 12 34 56 78 and boot signature 99 CC written to MBR.")
    update_disk(disk["Number"])
    time.sleep(0.6)
    disk2 = require_external(serial)
    st2 = inspect_drive(disk2)
    if st2.get("error"):
        raise DriveError(st2["error"])
    if st2["gpt"]["state"] != "STANDARD":
        raise DriveError(f"After format, GPT was not detected as standard ({st2['gpt']['state']}).")
    if st2["mbr"]["mode"] != "XBOX":
        raise DriveError("After format, Xbox mode could not be verified.")
    lbl = st2["ntfs"].get("label") or "-"
    return ("Standard Xbox format completed.\n"
            "Standard GPT + NTFS partition + disk signature 12 34 56 78 + boot signature 99 CC.\n"
            f"NTFS: {lbl} — {human_size(st2['ntfs'].get('part_size') or 0)}\n"
            "Disconnect the drive from the PC now and plug it into the console (the console should not need to format it again).")


def action_restore_backup(serial: str, folder: str, log) -> str:
    disk = require_external(serial)
    meta_p = Path(folder) / "meta.json"
    if not meta_p.exists():
        raise DriveError("meta.json was not found in this backup")
    meta = json.loads(meta_p.read_text(encoding="utf-8-sig"))
    if (meta.get("serial") or "").strip().upper() != (disk.get("SerialNumber") or "").strip().upper():
        raise DriveError("This backup's serial does not match the selected drive; restore cancelled.")
    sectors = meta.get("sectors") or []
    if not sectors:
        raise DriveError("This backup contains no sectors")
    for it in sectors:
        if not (Path(folder) / it["file"]).exists():
            raise DriveError(f"Backup file is missing: {it['file']}")
    log("Dismounting volumes before restore...")
    try:
        dismount_disk_volumes(disk["Number"], log)
    except Exception as ex:
        log(f"Dismount: {ex}")
    with RawDisk(disk["Number"], writable=True) as rd:
        # write non-zero LBAs first, MBR last
        items = sorted(sectors, key=lambda x: (x["lba"] == 0, x["lba"]))
        for it in items:
            data = (Path(folder) / it["file"]).read_bytes()
            if len(data) != SECTOR:
                raise DriveError(f"Backup file {it['file']} has an invalid size")
            rd.write_at(int(it["lba"]) * SECTOR, data)
        rd.flush()
        log(f"{len(items)} sectors restored from backup.")
    update_disk(disk["Number"])
    time.sleep(0.6)
    return (f"Backup '{meta.get('created', '')} — {meta.get('reason', '')}' restored successfully.\n"
            "Click Refresh to see the new state.")


# ----------------------------------------------------------------------------
# Settings (per-user, %LOCALAPPDATA%\Loopayeh\XboxDriveManager)
# ----------------------------------------------------------------------------
DEFAULT_SETTINGS = {
    "auto_update_check": True,
    "about_shown": False,
}


def load_settings() -> dict:
    data = dict(DEFAULT_SETTINGS)
    try:
        p = settings_path()
        if p.exists():
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for k in DEFAULT_SETTINGS:
                    if k in loaded:
                        data[k] = loaded[k]
    except Exception:
        pass
    return data


def save_settings(data: dict) -> bool:
    try:
        p = settings_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return True
    except Exception:
        return False


# ----------------------------------------------------------------------------
# Updates (GitHub Releases, stdlib only)
# ----------------------------------------------------------------------------
def parse_version(s) -> tuple:
    """'v1.4.2' -> (1, 4, 2). Non-numeric parts count as 0."""
    s = (s or "").strip()
    if s[:1].lower() == "v":
        s = s[1:]
    out = []
    for part in s.split("."):
        digits = ""
        for ch in part:
            if ch.isdigit():
                digits += ch
            else:
                break
        out.append(int(digits) if digits else 0)
    return tuple(out) or (0,)


def is_newer(latest_tag, current=APP_VERSION) -> bool:
    a = parse_version(latest_tag)
    b = parse_version(current)
    n = max(len(a), len(b))
    a += (0,) * (n - len(a))
    b += (0,) * (n - len(b))
    return a > b


def update_repo() -> str:
    return os.environ.get("XDM_UPDATE_REPO") or UPDATE_REPO


def update_api_url() -> str:
    return os.environ.get("XDM_UPDATE_API") or f"https://api.github.com/repos/{update_repo()}/releases/latest"


def fetch_latest_release(timeout=12):
    """Return (release, None) or (None, error). Never raises.

    release = {tag, name, body, html_url, assets: [{name, url, size}]}
    error is one of: "not_found", "offline", "bad_response", "HTTP <code>".
    """
    url = update_api_url()
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{update_repo()} updater ({APP_TITLE})",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None, "not_found"
        return None, f"HTTP {e.code}"
    except Exception:
        return None, "offline"
    if not isinstance(data, dict) or not data.get("tag_name"):
        return None, "bad_response"
    assets = []
    for a in data.get("assets") or []:
        if isinstance(a, dict) and a.get("browser_download_url"):
            assets.append({
                "name": a.get("name", "") or "",
                "url": a["browser_download_url"],
                "size": a.get("size", 0) or 0,
            })
    release = {
        "tag": data.get("tag_name", ""),
        "name": data.get("name", "") or data.get("tag_name", ""),
        "body": data.get("body", "") or "",
        "html_url": data.get("html_url", "") or "",
        "assets": assets,
    }
    return release, None


def pick_setup_asset(info):
    """Best Setup installer asset: XboxDriveManager-Setup*.exe first, else any *setup*.exe."""
    assets = (info or {}).get("assets") or []
    exes = [a for a in assets if (a.get("name") or "").lower().endswith(".exe") and a.get("url")]
    if not exes:
        return None
    for a in exes:
        n = a["name"].lower()
        if n.startswith("xboxdrivemanager-setup") or n.startswith("xbox drive manager setup"):
            return a
    for a in exes:
        if "setup" in a["name"].lower():
            return a
    return None


def download_update(url, dest, progress=None, timeout=180):
    """Download url to dest. progress(got_bytes, total_bytes) is optional."""
    req = urllib.request.Request(url, headers={"User-Agent": "xbox-drive-manager-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dest, "wb") as f:
        try:
            total = int(r.headers.get("Content-Length") or 0)
        except Exception:
            total = 0
        got = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if progress:
                try:
                    progress(got, total)
                except Exception:
                    pass


def default_installed_exe() -> Path:
    """Where the per-user Setup installs the app by default."""
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Programs" / "Xbox Drive Manager" / "Xbox Drive Manager.exe"


def launch_setup_update(setup_path, relaunch_exe) -> bool:
    """Run Setup silently in a helper batch, then reopen the app.

    The helper waits for Setup to finish, starts the (new) exe and cleans up.
    Returns True when the helper was started; the caller should exit.
    """
    try:
        setup_path = os.path.abspath(str(setup_path))
        relaunch_exe = os.path.abspath(str(relaunch_exe))
        tmp = Path(setup_path).parent
        bat = tmp / "install_update.bat"
        lines = [
            "@echo off",
            f'start "" /wait "{setup_path}" /SP- /SILENT /NORESTART /CLOSEAPPLICATIONS',
            f'start "" "{relaunch_exe}"',
            f'del "{setup_path}" >nul 2>&1',
            'del "%~f0" >nul 2>&1',
        ]
        text = "\r\n".join(lines) + "\r\n"
        try:
            bat.write_text(text, encoding="mbcs", errors="replace")
        except Exception:
            bat.write_text(text, encoding="utf-8")
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(["cmd.exe", "/c", str(bat)], close_fds=True, creationflags=flags)
        return True
    except Exception:
        return False


def open_url(url):
    try:
        if url:
            webbrowser.open(url)
    except Exception:
        pass


# ----------------------------------------------------------------------------
# In-app guide + changelog content
# ----------------------------------------------------------------------------
GUIDE_CONTENT = [
    ("title", "Xbox Drive Manager — Guide"),
    ("sub", "Repair GPT, switch PC / Xbox mode, back up and restore Xbox external drives on Windows."),
    ("h", "QUICK START"),
    ("body", "1. Plug the Xbox external drive into a USB port on this PC."),
    ("body", "2. Start Xbox Drive Manager and click Yes on the UAC prompt. Raw disk access needs Administrator."),
    ("body", "3. Select the drive in the Drives list. Only external USB drives are listed; internal disks are never shown."),
    ("body", "4. Read the status banner:"),
    ("li", "•  Ready for Xbox ✓ — the drive is ready for the console. Eject it safely and plug it into the Xbox."),
    ("li", "•  Ready in Windows ✓ — the drive is in PC mode and mounted in File Explorer (for example J:)."),
    ("li", "•  Legacy Xbox GPT / Mixed — click Fix GPT (Normalize CRC) first."),
    ("body", "5. Run the action you need. Every write is backed up first."),
    ("h", "DRIVE MODES"),
    ("body", "Xbox mode (boot signature 99 CC): the console recognizes the drive."),
    ("body", "PC mode (boot signature 55 AA): Windows mounts the NTFS volume in Explorer so you can copy Xbox game packages."),
    ("li", "•  Switch to PC Mode (Windows) safely dismounts the drive, writes 55 AA, rescans the disk and mounts it in Windows."),
    ("li", "•  Switch to Xbox Mode (Console) writes 99 CC (and normalizes the GPT if needed) so the console can use the drive again."),
    ("warn", "Switching never erases data, but the drive only appears on one side at a time — switch back before using it on the other."),
    ("h", "FIX GPT (NORMALIZE CRC)"),
    ("body", "Old Xbox firmware wrote the GPT partition-entry-array CRC over the whole 512-byte sector instead of numEntries × entrySize (128 bytes here). Windows rejects that GPT and shows \"GPT Protective Partition\" or RAW, and the console may not accept the drive."),
    ("body", "Fix GPT recomputes the standard CRC in both the primary and backup GPT headers. Partition entries and NTFS data are not touched, and a backup is created first."),
    ("h", "BACKUP & RESTORE"),
    ("body", "Backup Now saves the drive's MBR and primary/backup GPT sectors (not game data) into the Backups folder. In the portable build that folder sits next to the EXE; in the installed build it lives in %LOCALAPPDATA%\\Loopayeh\\XboxDriveManager\\Backups."),
    ("body", "Restore Backup writes a previously saved MBR/GPT back to the selected drive. Use it to undo a change or recover a damaged header."),
    ("warn", "Keep the Backups folder. Never restore an old \"original / legacy\" backup onto a drive that is already working."),
    ("h", "FORMAT STANDARD XBOX — ERASES ALL DATA"),
    ("body", "Runs clean → GPT → NTFS, then writes disk signature 12 34 56 78 and boot signature 99 CC. Use it only for a new or empty drive that should become a standard Xbox drive. It asks you to type the drive serial to confirm."),
    ("warn", "If the console asks to format a drive that already contains your games, do NOT confirm."),
    ("h", "TROUBLESHOOTING"),
    ("li", "•  \"needs Administrator access\" — start the app from the EXE or its shortcut and click Yes on the UAC prompt."),
    ("li", "•  Drive not listed — only external USB drives are shown; check the USB cable/port and click Refresh / Scan."),
    ("li", "•  \"volume is still in use\" — close File Explorer windows and any app using the drive, then try again."),
    ("li", "•  No drive letter after switching to PC mode — click Refresh / Scan, or unplug and reconnect the drive."),
    ("li", "•  Console shows \"Format storage device\" — do not accept; switch the drive back to Xbox mode and run Fix GPT if needed."),
    ("li", "•  Update check fails — you are offline, or no GitHub release has been published yet."),
]

CHANGELOG_CONTENT = [
    ("title", "What's new"),
    ("sub", f"Xbox Drive Manager v{APP_VERSION} — release history"),
    ("h", "v1.4"),
    ("li", "•  Windows Setup installer (per-user; installs the folder build for fast startup; Start Menu + desktop shortcut + uninstaller)."),
    ("li", "•  In-app Guide, About & Credits dialog, and What's new."),
    ("li", "•  Update checker: checks GitHub Releases, downloads the Setup, installs it silently and reopens the app."),
    ("li", "•  \"Check for updates on startup\" option in About (saved in settings.json)."),
    ("li", "•  Installed build keeps settings and backups in %LOCALAPPDATA%\\Loopayeh\\XboxDriveManager."),
    ("li", "•  GitHub-ready repository files: README, LICENSE, GUIDE, CHANGELOG, build script and tests."),
    ("h", "v1.3"),
    ("li", "•  Final logo: our L mark with the Xbox sphere in its open corner."),
    ("h", "v1.2"),
    ("li", "•  Graphite UI shared with PKG Sender / Game Library."),
    ("li", "•  Standalone single-file EXE with Administrator manifest and version metadata."),
    ("h", "v1.0"),
    ("li", "•  Core tool: GPT CRC repair, Xbox / PC mode switching, backup & restore, standard Xbox format."),
]


# ----------------------------------------------------------------------------
# GUI
# ----------------------------------------------------------------------------
class BackupDialog(tk.Toplevel):
    def __init__(self, app, restore_callback):
        super().__init__(app.root)
        self.app = app
        self.restore_callback = restore_callback
        self.title("Restore Backup")
        self.geometry("920x460")
        self.minsize(820, 400)
        self.transient(app.root)
        self.grab_set()
        self.configure(bg=G_BG)

        outer = tk.Frame(self, bg=G_BG)
        outer.pack(fill="both", expand=True, padx=18, pady=16)
        tk.Label(outer, text="Restore Backup", bg=G_BG, fg=G_TEXT,
                 font=(FONT, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(outer,
                 text="Available MBR/GPT sector backups. Restoring writes the saved sectors back to the selected drive.",
                 bg=G_BG, fg=G_MUTED, font=(FONT, 9), anchor="w").pack(fill="x", pady=(2, 10))

        card = tk.Frame(outer, bg=G_PANEL, highlightbackground=G_LINE, highlightthickness=1)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=G_PANEL)
        inner.pack(fill="both", expand=True, padx=8, pady=8)

        cols = ("date", "serial", "reason", "boot", "gpt", "label")
        self.tree = ttk.Treeview(inner, columns=cols, show="headings", height=10, selectmode="browse")
        heads = {"date": "Date", "serial": "Serial", "reason": "Reason", "boot": "Boot",
                 "gpt": "GPT", "label": "Volume"}
        widths = {"date": 150, "serial": 150, "reason": 180, "boot": 70, "gpt": 110, "label": 120}
        for c in cols:
            self.tree.heading(c, text=heads[c])
            self.tree.column(c, width=widths[c], anchor="center")
        vsb = ttk.Scrollbar(inner, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self._restore())

        btns = tk.Frame(outer, bg=G_BG)
        btns.pack(fill="x", pady=(12, 0))
        ttk.Button(btns, text="Restore Selected", style="Primary.TButton",
                   command=self._restore).pack(side="left")
        ttk.Button(btns, text="Close", style="Ghost.TButton", command=self.destroy).pack(side="right")

        self._items = {}
        self._refresh()

    def _refresh(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        self._items = {}
        for it in list_backups():
            meta = it["meta"]
            iid = self.tree.insert("", "end", values=(
                (meta.get("created") or "").replace("T", " "),
                meta.get("serial", ""),
                meta.get("reason", ""),
                meta.get("mbr_boot_sig", ""),
                meta.get("gpt_state", ""),
                meta.get("ntfs_label", ""),
            ))
            self._items[iid] = it["folder"]

    def _restore(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Select", "Please select a backup.", parent=self)
            return
        folder = self._items.get(sel[0])
        if folder:
            self.destroy()
            self.restore_callback(folder)


# ----------------------------------------------------------------------------
# Dialogs: Guide, What's new, About & Credits, Update available
# ----------------------------------------------------------------------------
def _apply_icon(win):
    try:
        ico = RESOURCE_DIR / "assets" / "logo.ico"
        if ico.exists():
            win.iconbitmap(str(ico))
    except Exception:
        pass


class GDlg(tk.Toplevel):
    """Graphite modal dialog base: centered on its owner, Escape closes."""

    def __init__(self, app, title, width, height, owner=None, resizable=False, modal=True):
        self.app = app
        self._owner = owner or app.root
        super().__init__(self._owner)
        self._modal = modal
        self._closed = False
        self._size = (width, height)
        self.withdraw()
        self.title(title)
        self.configure(bg=G_BG)
        self.resizable(resizable, resizable)
        try:
            self.transient(self._owner)
        except Exception:
            pass
        _apply_icon(self)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda e: self._close())
        if modal:
            app.modal_depth = getattr(app, "modal_depth", 0) + 1

    def _show_centered(self):
        self.update_idletasks()
        w, h = self._size
        try:
            ox, oy = self._owner.winfo_rootx(), self._owner.winfo_rooty()
            ow, oh = self._owner.winfo_width(), self._owner.winfo_height()
            x = ox + max(0, (ow - w) // 2)
            y = oy + max(0, (oh - h) // 2)
        except Exception:
            x, y = 120, 80
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.deiconify()
        self.lift()
        if self._modal:
            try:
                self.grab_set()
            except Exception:
                pass
            try:
                self.focus_set()
            except Exception:
                pass

    def _close(self):
        if self._closed:
            return
        self._closed = True
        if self._modal:
            self.app.modal_depth = max(0, getattr(self.app, "modal_depth", 1) - 1)
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()


def _fill_rich_text(txt: tk.Text, content):
    """Insert (tag, text) pairs into a read-only Graphite text viewer."""
    txt.tag_configure("title", font=(FONT, 17, "bold"), foreground=G_TEXT, spacing3=2)
    txt.tag_configure("sub", font=(FONT, 10), foreground=G_MUTED, spacing3=10)
    txt.tag_configure("h", font=(FONT, 9, "bold"), foreground="#E4E4E7", spacing1=12, spacing3=4)
    txt.tag_configure("body", font=(FONT, 10), foreground="#C4C4CC", spacing1=2, spacing3=5)
    txt.tag_configure("li", font=(FONT, 10), foreground="#C4C4CC", spacing1=1, spacing3=4,
                      lmargin1=8, lmargin2=24)
    txt.tag_configure("warn", font=(FONT, 10), foreground=G_WARNING, spacing1=3, spacing3=6,
                      lmargin1=8, lmargin2=8)
    for tag, text in content:
        txt.insert("end", text + "\n", tag)
    txt.configure(state="disabled")


def _rich_text_card(parent):
    wrap = tk.Frame(parent, bg=G_PANEL, highlightbackground=G_LINE, highlightthickness=1)
    wrap.pack(fill="both", expand=True)
    txt = tk.Text(wrap, bg=G_PANEL, fg="#C4C4CC", relief="flat", bd=0, highlightthickness=0,
                  wrap="word", padx=14, pady=12, cursor="arrow", font=(FONT, 10))
    ysb = ttk.Scrollbar(wrap, orient="vertical", command=txt.yview)
    txt.configure(yscrollcommand=ysb.set)
    txt.pack(side="left", fill="both", expand=True)
    ysb.pack(side="right", fill="y")
    txt.bind("<MouseWheel>", lambda e: txt.yview_scroll(int(-e.delta / 120), "units"))
    return txt


class GuideDialog(GDlg):
    def __init__(self, app):
        super().__init__(app, f"{APP_TITLE} guide", 700, 800, resizable=True)
        self.minsize(600, 560)
        outer = tk.Frame(self, bg=G_BG)
        outer.pack(fill="both", expand=True, padx=16, pady=14)
        card = tk.Frame(outer, bg=G_PANEL, highlightbackground=G_LINE, highlightthickness=1)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=G_PANEL)
        inner.pack(fill="both", expand=True, padx=14, pady=12)
        txt = _rich_text_card(inner)
        _fill_rich_text(txt, GUIDE_CONTENT)
        bottom = tk.Frame(inner, bg=G_PANEL)
        bottom.pack(fill="x", pady=(10, 0))
        tk.Label(bottom, text="A copy of this guide is included as GUIDE.md", bg=G_PANEL,
                 fg=G_DIM, font=(FONT, 8)).pack(side="left")
        ttk.Button(bottom, text="Close", style="Primary.TButton", command=self._close).pack(side="right")
        self._show_centered()


class ChangelogDialog(GDlg):
    def __init__(self, app, owner=None):
        super().__init__(app, "What's new", 620, 600, owner=owner, resizable=True)
        self.minsize(520, 420)
        outer = tk.Frame(self, bg=G_BG)
        outer.pack(fill="both", expand=True, padx=16, pady=14)
        card = tk.Frame(outer, bg=G_PANEL, highlightbackground=G_LINE, highlightthickness=1)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=G_PANEL)
        inner.pack(fill="both", expand=True, padx=14, pady=12)
        txt = _rich_text_card(inner)
        _fill_rich_text(txt, CHANGELOG_CONTENT)
        bottom = tk.Frame(inner, bg=G_PANEL)
        bottom.pack(fill="x", pady=(10, 0))
        ttk.Button(bottom, text="Close", style="Primary.TButton", command=self._close).pack(side="right")
        self._show_centered()


class AboutDialog(GDlg):
    def __init__(self, app, owner=None, on_close=None):
        super().__init__(app, f"About {APP_TITLE}", 470, 620, owner=owner, resizable=False)
        self._addr = SUPPORT_ADDR
        self._on_close_cb = on_close
        self._logo = None
        outer = tk.Frame(self, bg=G_BG)
        outer.pack(fill="both", expand=True, padx=16, pady=14)
        card = tk.Frame(outer, bg=G_PANEL, highlightbackground=G_LINE, highlightthickness=1)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=G_PANEL)
        inner.pack(fill="both", expand=True, padx=20, pady=14)

        logo_path = RESOURCE_DIR / "assets" / "logo_96.png"
        if logo_path.exists():
            try:
                self._logo = tk.PhotoImage(file=str(logo_path))
                tk.Label(inner, image=self._logo, bg=G_PANEL, bd=0).pack()
            except Exception:
                pass
        tk.Label(inner, text=f"{APP_TITLE} v{APP_VERSION}", bg=G_PANEL, fg=G_TEXT,
                 font=(FONT, 15, "bold")).pack(pady=(7, 0))
        tk.Label(inner, text=f"Made by {APP_PUBLISHER}", bg=G_PANEL, fg=G_MUTED,
                 font=(FONT, 10)).pack(pady=(2, 8))

        box = tk.Frame(inner, bg="#161618", highlightbackground=G_LINE, highlightthickness=1)
        box.pack(fill="x", padx=2)
        binner = tk.Frame(box, bg="#161618")
        binner.pack(fill="x", padx=12, pady=10)
        tk.Label(binner,
                 text="Manage Xbox external drives on Windows — GPT repair, PC / Xbox mode switching, backup & restore.",
                 bg="#161618", fg="#E4E4E7", font=(FONT, 10), wraplength=350,
                 justify="center").pack(fill="x")
        tk.Label(binner,
                 text="If you enjoy what I build and want to support my work, you can help.",
                 bg="#161618", fg=G_MUTED, font=(FONT, 9), wraplength=350,
                 justify="center").pack(fill="x", pady=(7, 0))
        tk.Label(binner, text="Every bit of support means a lot. 💙",
                 bg="#161618", fg="#E4E4E7", font=(FONT, 10), wraplength=350,
                 justify="center").pack(fill="x", pady=(2, 0))
        tk.Label(binner, text="USDT (BEP-20) — click the address to copy:",
                 bg="#161618", fg=G_DIM, font=(FONT, 8), wraplength=350,
                 justify="center").pack(fill="x", pady=(8, 4))
        self.btn_addr = tk.Button(binner, text=SUPPORT_ADDR, bg="#101012", fg="#E4E4E7",
                                  activebackground=G_GHOST, activeforeground=G_TEXT,
                                  font=("Consolas", 8), relief="flat", bd=0, highlightthickness=1,
                                  highlightbackground=G_LINE, cursor="hand2", padx=8, pady=5,
                                  command=self._copy_addr)
        self.btn_addr.pack()

        links = tk.Frame(inner, bg=G_PANEL)
        links.pack(pady=(10, 0))
        ttk.Button(links, text="Links", style="Small.TButton",
                   command=lambda: open_url(LINKS_URL)).pack(side="left", padx=3)
        ttk.Button(links, text="Support", style="Small.TButton",
                   command=lambda: open_url(SUPPORT_URL)).pack(side="left", padx=3)
        ttk.Button(links, text="☕ خرید قهوه برای من", style="Small.TButton",
                   command=lambda: open_url(COFFEE_URL)).pack(side="left", padx=3)

        credits = (f"Credits — Built by {APP_PUBLISHER} with Python, Tkinter & PyInstaller. "
                   "Logo: our L mark + Xbox sphere. Xbox is a trademark of Microsoft Corporation; "
                   "this is an unofficial community tool, not affiliated with Microsoft.")
        tk.Label(inner, text=credits, bg=G_PANEL, fg=G_DIM, font=(FONT, 8), wraplength=380,
                 justify="center").pack(fill="x", pady=(10, 0))

        self.auto_var = tk.IntVar(value=1 if load_settings().get("auto_update_check", True) else 0)
        chk = tk.Checkbutton(inner, text="Check for updates on startup", variable=self.auto_var,
                             command=self._toggle_auto, bg=G_PANEL, fg=G_MUTED,
                             activebackground=G_PANEL, activeforeground=G_TEXT,
                             selectcolor="#101012", highlightthickness=0, bd=0,
                             font=(FONT, 9), cursor="hand2")
        chk.pack(pady=(8, 0))

        row = tk.Frame(inner, bg=G_PANEL)
        row.pack(fill="x", pady=(10, 0))
        ttk.Button(row, text="What's new", style="Small.TButton",
                   command=self._open_changelog).pack(side="left")
        ttk.Button(row, text="Close", style="Primary.TButton", command=self._close).pack(side="right")
        self._show_centered()

    def _copy_addr(self):
        try:
            self.clipboard_clear()
            self.clipboard_append(self._addr)
            self.update()
            self.btn_addr.configure(text="Copied ✓")
            self.after(1400, self._reset_addr)
        except Exception:
            pass

    def _reset_addr(self):
        try:
            if self.btn_addr.winfo_exists():
                self.btn_addr.configure(text=self._addr)
        except Exception:
            pass

    def _toggle_auto(self):
        st = load_settings()
        st["auto_update_check"] = bool(self.auto_var.get())
        save_settings(st)

    def _open_changelog(self):
        try:
            self.grab_release()
        except Exception:
            pass
        dlg = ChangelogDialog(self.app, owner=self)
        self.wait_window(dlg)
        try:
            if self.winfo_exists():
                self.grab_set()
        except Exception:
            pass

    def _close(self):
        if self._closed:
            return
        cb = self._on_close_cb
        self._on_close_cb = None
        super()._close()
        if cb:
            try:
                cb()
            except Exception:
                pass


class UpdateDialog(GDlg):
    def __init__(self, app, info):
        super().__init__(app, "Update available", 580, 560, resizable=False)
        self.info = info
        self.asset = pick_setup_asset(info)
        self._busy = False
        outer = tk.Frame(self, bg=G_BG)
        outer.pack(fill="both", expand=True, padx=16, pady=14)
        card = tk.Frame(outer, bg=G_PANEL, highlightbackground=G_LINE, highlightthickness=1)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=G_PANEL)
        inner.pack(fill="both", expand=True, padx=16, pady=14)

        tk.Label(inner, text="⬆  Update available", bg=G_PANEL, fg=G_TEXT,
                 font=(FONT, 15, "bold"), anchor="w").pack(fill="x")
        latest = info.get("name") or info.get("tag") or "New release"
        tk.Label(inner, text=f"{latest}   ·   you have v{APP_VERSION}", bg=G_PANEL, fg=G_MUTED,
                 font=(FONT, 10), anchor="w").pack(fill="x", pady=(2, 10))

        notes_wrap = tk.Frame(inner, bg="#161618", highlightbackground=G_LINE, highlightthickness=1)
        notes_wrap.pack(fill="both", expand=True)
        self.txt_notes = tk.Text(notes_wrap, bg="#161618", fg="#C4C4CC", font=(FONT, 9),
                                 wrap="word", relief="flat", bd=0, padx=10, pady=8,
                                 highlightthickness=0, height=10, cursor="arrow")
        ysb = ttk.Scrollbar(notes_wrap, orient="vertical", command=self.txt_notes.yview)
        self.txt_notes.configure(yscrollcommand=ysb.set)
        self.txt_notes.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        body = (info.get("body") or "").strip() or "No release notes were provided."
        self.txt_notes.insert("1.0", body)
        self.txt_notes.configure(state="disabled")

        self.lbl_progress = tk.Label(inner, text="", bg=G_PANEL, fg=G_MUTED, font=(FONT, 9),
                                     anchor="w", justify="left", wraplength=500)
        self.lbl_progress.pack(fill="x", pady=(10, 3))
        self.pbar = ttk.Progressbar(inner, mode="determinate", maximum=100)
        self.pbar.pack(fill="x")

        row = tk.Frame(inner, bg=G_PANEL)
        row.pack(fill="x", pady=(12, 0))
        self.btn_later = ttk.Button(row, text="Later", style="Small.TButton", command=self._close)
        self.btn_later.pack(side="left")
        if info.get("html_url"):
            ttk.Button(row, text="Open release page", style="Small.TButton",
                       command=lambda: open_url(info.get("html_url", ""))).pack(side="left", padx=(6, 0))
        self.btn_install = ttk.Button(row, text="Download & install", style="Primary.TButton",
                                      command=self._download_and_install)
        self.btn_install.pack(side="right")
        if not self.asset:
            self.btn_install.state(["disabled"])
            self.lbl_progress.configure(text="No installer (.exe) was found in this release.")
        else:
            if is_installed_build():
                hint = "Setup will be downloaded, installed silently, and the app will reopen."
            else:
                hint = "Setup will be downloaded and installed to the default per-user folder, then the app will reopen."
            self.lbl_progress.configure(text=hint)
        self._show_centered()

    def _download_and_install(self):
        if self._busy or not self.asset:
            return
        self._busy = True
        try:
            self.btn_install.state(["disabled"])
            self.btn_later.state(["disabled"])
        except Exception:
            pass
        self.pbar.configure(mode="determinate", maximum=100, value=0)
        name = os.path.basename(self.asset.get("name") or "XboxDriveManager-Setup.exe") or "XboxDriveManager-Setup.exe"
        if not name.lower().endswith(".exe"):
            name += ".exe"
        tmpdir = Path(tempfile.gettempdir()) / ("xdm_update_" + uuid.uuid4().hex[:10])
        tmpdir.mkdir(parents=True, exist_ok=True)
        dest = tmpdir / name
        self.lbl_progress.configure(text=f"Downloading {name}…")
        progress_q = queue.Queue()
        self._dl_queue = progress_q
        self._dl_name = name
        self._dl_dest = dest

        def work():
            try:
                download_update(self.asset["url"], str(dest),
                                lambda got, total: progress_q.put(("progress", got, total)))
                progress_q.put(("done", None, dest))
            except Exception as ex:
                progress_q.put(("done", str(ex), dest))

        threading.Thread(target=work, daemon=True).start()
        self.after(60, self._poll_download)

    def _poll_download(self):
        if not self.winfo_exists():
            return
        q = getattr(self, "_dl_queue", None)
        if q is None:
            return
        while True:
            try:
                msg = q.get_nowait()
            except queue.Empty:
                break
            if msg[0] == "progress":
                _, got, total = msg
                if total > 0:
                    pct = min(100, int(got * 100 / total))
                    self.pbar.configure(value=pct)
                    self.lbl_progress.configure(
                        text=f"Downloading {self._dl_name}… {pct}%  ({got / 1048576:.1f} / {total / 1048576:.1f} MB)")
                else:
                    self.lbl_progress.configure(text=f"Downloading {self._dl_name}… {got / 1048576:.1f} MB")
            elif msg[0] == "done":
                self._download_done(msg[1], msg[2])
                return
        self.after(60, self._poll_download)

    def _download_done(self, err, dest: Path):
        if not self.winfo_exists():
            return
        if err or not dest.exists() or dest.stat().st_size <= 0:
            self._busy = False
            self.lbl_progress.configure(text="Download failed: " + (err or "empty file"))
            self._reenable()
            return
        expected = int(self.asset.get("size") or 0)
        if expected and dest.stat().st_size != expected:
            self._busy = False
            self.lbl_progress.configure(text=f"Download incomplete ({dest.stat().st_size:,} of {expected:,} bytes).")
            self._reenable()
            return
        self.pbar.configure(value=100)
        self.lbl_progress.configure(text="Installing — the app will close and reopen when finished.")
        self.update_idletasks()
        target = sys.executable if is_installed_build() else str(default_installed_exe())
        if launch_setup_update(str(dest), target):
            self.app.root.after(350, self.app.root.destroy)
        else:
            self._busy = False
            self.lbl_progress.configure(text="Could not start the Setup installer.")
            self._reenable()

    def _reenable(self):
        try:
            self.btn_install.state(["!disabled"])
            self.btn_later.state(["!disabled"])
        except Exception:
            pass

    def _close(self):
        if self._busy:
            return
        super()._close()


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"{APP_TITLE} v{APP_VERSION}")
        self.root.geometry("1140x860")
        self.root.minsize(1040, 780)
        self.root.configure(bg=G_BG)
        self._set_window_icon()
        self.busy = False
        self.states = {}         # key -> state dict
        self.disk_keys = {}      # iid -> key
        self.current_key = None
        self._logo_img = None
        self.modal_depth = 0
        self._update_checking = False
        self._cached_update = None
        self._build_style()
        self._build_ui()
        self.refresh()

    def _set_window_icon(self):
        try:
            ico = RESOURCE_DIR / "assets" / "logo.ico"
            if ico.exists():
                self.root.iconbitmap(str(ico))
        except Exception:
            pass

    # ---------------- style ----------------
    def _build_style(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure(".", font=(FONT, 10), background=G_BG, foreground=G_TEXT)
        st.configure("TFrame", background=G_BG)
        st.configure("TLabel", background=G_BG, foreground=G_TEXT)

        # Dark Treeview
        st.configure("Treeview", rowheight=26, font=(FONT, 10), background=G_CARD,
                     fieldbackground=G_CARD, foreground=G_TEXT, borderwidth=0, relief="flat",
                     bordercolor=G_LINE, lightcolor=G_CARD, darkcolor=G_CARD)
        st.map("Treeview", background=[("selected", "#3A3A42")], foreground=[("selected", "#FFFFFF")],
               bordercolor=[("selected", G_LINE)])
        st.configure("Treeview.Heading", font=(FONT, 9, "bold"), background=G_HEADER,
                     foreground=G_MUTED, relief="flat", borderwidth=0, padding=(6, 5),
                     bordercolor=G_LINE, lightcolor=G_HEADER, darkcolor=G_HEADER)
        st.map("Treeview.Heading", background=[("active", G_CARD2)])

        # Scrollbar
        st.configure("Vertical.TScrollbar", background=G_CARD2, troughcolor=G_BG,
                     bordercolor=G_BG, arrowcolor=G_MUTED, darkcolor=G_CARD2,
                     lightcolor=G_CARD2, borderwidth=0, relief="flat")
        st.map("Vertical.TScrollbar", background=[("active", "#44444C")])
        st.configure("Horizontal.TProgressbar", background=G_ACCENT, troughcolor="#141416",
                     bordercolor=G_LINE, lightcolor=G_ACCENT, darkcolor=G_ACCENT,
                     borderwidth=0, thickness=8)
        st.map("Horizontal.TProgressbar", background=[("active", G_ACCENT)])

        def flat_button(name, bg, fg, hover, dis_bg, dis_fg, padding=(14, 7), font=None):
            font = font or (FONT, 10, "bold")
            st.configure(name, background=bg, foreground=fg, padding=padding, font=font,
                         borderwidth=0, relief="flat", focusthickness=0,
                         lightcolor=bg, darkcolor=bg, bordercolor=bg)
            st.map(name,
                   background=[("disabled", dis_bg), ("pressed", hover), ("active", hover)],
                   foreground=[("disabled", dis_fg)],
                   lightcolor=[("disabled", dis_bg), ("pressed", hover), ("active", hover)],
                   darkcolor=[("disabled", dis_bg), ("pressed", hover), ("active", hover)],
                   bordercolor=[("disabled", dis_bg), ("pressed", hover), ("active", hover)])

        # Graphite button hierarchy: silver primary, dark ghost, semantic Xbox/danger.
        flat_button("Primary.TButton", G_ACCENT, G_ACCENT_FG, G_ACCENT_HOVER, "#242428", G_DIM)
        flat_button("Ghost.TButton", G_GHOST, "#E4E4E7", G_GHOST_HOVER, "#212124", "#5F5F68")
        flat_button("Xbox.TButton", "#173C30", "#6EE7B7", "#1E4A3B", "#1C2421", "#4A5A54")
        flat_button("Danger.TButton", "#3A1F22", G_DANGER, "#4A262A", "#241B1C", "#6B4A4C")
        flat_button("Small.TButton", G_GHOST, "#D4D4D8", G_GHOST_HOVER, "#1D1D20", "#5F5F68",
                    padding=(10, 4), font=(FONT, 9))

        self.status_styles = {
            "green": ("#16251F", G_SUCCESS),
            "blue": ("#26262A", G_TEXT),       # neutral "ready in Windows" state (Graphite, no blue)
            "amber": ("#2A2318", G_WARNING),
            "red": ("#2B1A1C", G_DANGER),
            "gray": ("#232326", G_MUTED),
        }
        for name, (bg, fg) in self.status_styles.items():
            st.configure(f"Status{name}.TLabel", background=bg, foreground=fg,
                         font=(FONT, 10, "bold"), padding=(11, 5))

    def _card(self, parent, title=None, subtitle=None):
        outer = tk.Frame(parent, bg=G_PANEL, highlightbackground=G_LINE, highlightthickness=1, bd=0)
        inner = tk.Frame(outer, bg=G_PANEL)
        inner.pack(fill="both", expand=True, padx=12, pady=8)
        if title:
            tk.Label(inner, text=title, bg=G_PANEL, fg=G_TEXT,
                     font=(FONT, 12, "bold"), anchor="w").pack(fill="x")
        if subtitle:
            tk.Label(inner, text=subtitle, bg=G_PANEL, fg=G_DIM,
                     font=(FONT, 9), anchor="w").pack(fill="x", pady=(1, 0))
        return outer, inner

    # ---------------- UI ----------------
    def _build_ui(self):
        # Header
        header = tk.Frame(self.root, bg=G_HEADER)
        header.pack(fill="x")
        hrow = tk.Frame(header, bg=G_HEADER)
        hrow.pack(fill="x", padx=18, pady=8)
        logo_path = RESOURCE_DIR / "assets" / "logo_64.png"
        if logo_path.exists():
            try:
                self._logo_img = tk.PhotoImage(file=str(logo_path))
                tk.Label(hrow, image=self._logo_img, bg=G_HEADER, bd=0).pack(side="left", padx=(0, 11))
            except Exception:
                pass
        left = tk.Frame(hrow, bg=G_HEADER)
        left.pack(side="left", fill="x", expand=True)
        tk.Label(left, text="Xbox Drive Manager", bg=G_HEADER, fg=G_TEXT,
                 font=(FONT, 17, "bold"), anchor="w").pack(anchor="w")
        tk.Label(left,
                 text="Xbox external drive manager — GPT repair · PC / Xbox mode · backups",
                 bg=G_HEADER, fg=G_MUTED, font=(FONT, 10), anchor="w").pack(anchor="w", pady=(1, 0))
        right = tk.Frame(hrow, bg=G_HEADER)
        right.pack(side="right")
        self.btn_about = ttk.Button(right, text="About", style="Small.TButton", command=self.open_about)
        self.btn_about.pack(side="right")
        self.btn_updates = ttk.Button(right, text="Check updates", style="Small.TButton",
                                      command=lambda: self._check_updates_async(manual=True))
        self.btn_updates.pack(side="right", padx=(0, 6))
        self.btn_guide = ttk.Button(right, text="Guide", style="Small.TButton", command=self.open_guide)
        self.btn_guide.pack(side="right", padx=(0, 6))
        self.btn_refresh_top = ttk.Button(right, text="⟳  Refresh / Scan", style="Small.TButton",
                                          command=self.refresh)
        self.btn_refresh_top.pack(side="right", padx=(0, 6))
        tk.Frame(self.root, bg=G_LINE, height=1).pack(fill="x")

        body = tk.Frame(self.root, bg=G_BG)
        body.pack(fill="both", expand=True, padx=18, pady=(8, 4))

        # Drive list
        card, inner = self._card(body, "Drives",
                                 "External USB drives only — internal and system disks are never listed or opened")
        card.pack(fill="x")
        cols = ("disk", "model", "serial", "size", "mode", "gpt", "win")
        heads = {"disk": "Disk", "model": "Model", "serial": "Serial", "size": "Size",
                 "mode": "Boot Mode", "gpt": "GPT", "win": "Windows"}
        widths = {"disk": 55, "model": 240, "serial": 150, "size": 95, "mode": 105, "gpt": 150, "win": 150}
        self.tree = ttk.Treeview(inner, columns=cols, show="headings", height=3, selectmode="browse")
        for c in cols:
            self.tree.heading(c, text=heads[c])
            self.tree.column(c, width=widths[c], anchor="center")
        self.tree.column("model", anchor="w")
        self.tree.pack(fill="x", pady=(8, 0))
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        # Details
        card, inner = self._card(body, "Selected drive")
        card.pack(fill="x", pady=(8, 0))
        self.vars = {}
        fields = [
            ("model", "Model"), ("serial", "Serial"),
            ("disk", "Disk number"), ("size", "Capacity"),
            ("mode", "Boot mode (MBR)"), ("dsig", "Disk signature"),
            ("gpt", "GPT"), ("ecrc", "Partition array CRC"),
            ("hdr", "GPT headers Pri / Bak"), ("ntfs", "NTFS"),
            ("win", "Windows volume"), ("part", "Partition"),
        ]
        grid = tk.Frame(inner, bg=G_PANEL)
        grid.pack(fill="x", pady=(8, 0))
        for i, (k, cap) in enumerate(fields):
            col = (i % 2) * 4
            row = i // 2
            tk.Label(grid, text=cap, bg=G_PANEL, fg=G_MUTED, font=(FONT, 9),
                     anchor="w").grid(row=row, column=col, sticky="w", padx=(0, 6), pady=2)
            v = tk.StringVar(value="-")
            self.vars[k] = v
            tk.Label(grid, textvariable=v, bg=G_PANEL, fg=G_TEXT, font=(FONT, 10, "bold"),
                     anchor="w").grid(row=row, column=col + 1, sticky="w", padx=(0, 20), pady=2)
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(5, weight=1)
        self.lbl_status = ttk.Label(inner, text="No drive selected", style="Statusgray.TLabel",
                                    anchor="w")
        self.lbl_status.pack(fill="x", pady=(8, 0))

        # Actions
        card, inner = self._card(body, "Actions")
        card.pack(fill="x", pady=(8, 0))
        row1 = tk.Frame(inner, bg=G_PANEL)
        row1.pack(fill="x", pady=(6, 0))
        self.btn_fix = ttk.Button(row1, text="Fix GPT (Normalize CRC)", style="Primary.TButton",
                                  command=self.on_fix_gpt)
        self.btn_fix.pack(side="left", padx=(0, 8))
        self.btn_pc = ttk.Button(row1, text="Switch to PC Mode (Windows)", style="Ghost.TButton",
                                 command=self.on_switch_pc)
        self.btn_pc.pack(side="left", padx=(0, 8))
        self.btn_xbox = ttk.Button(row1, text="Switch to Xbox Mode (Console)", style="Xbox.TButton",
                                   command=self.on_switch_xbox)
        self.btn_xbox.pack(side="left", padx=(0, 8))
        row2 = tk.Frame(inner, bg=G_PANEL)
        row2.pack(fill="x", pady=(6, 0))
        self.btn_backup = ttk.Button(row2, text="Backup Now", style="Small.TButton",
                                     command=self.on_backup_now)
        self.btn_backup.pack(side="left", padx=(0, 8))
        self.btn_restore = ttk.Button(row2, text="Restore Backup…", style="Small.TButton",
                                      command=self.on_open_restore)
        self.btn_restore.pack(side="left", padx=(0, 8))
        self.btn_format = ttk.Button(row2, text="Format Standard Xbox (erases all data)", style="Danger.TButton",
                                     command=self.on_format_xbox)
        self.btn_format.pack(side="right")

        # Activity log
        card = tk.Frame(body, bg="#141416", highlightbackground=G_LINE, highlightthickness=1, bd=0)
        card.pack(fill="both", expand=True, pady=(8, 0))
        lhead = tk.Frame(card, bg="#141416")
        lhead.pack(fill="x", padx=12, pady=(5, 0))
        tk.Label(lhead, text="Activity log", bg="#141416", fg=G_MUTED,
                 font=(FONT, 10, "bold"), anchor="w").pack(side="left")
        lbody = tk.Frame(card, bg="#141416")
        lbody.pack(fill="both", expand=True, padx=8, pady=(2, 4))
        self.txt_log = tk.Text(lbody, height=4, bg="#141416", fg="#C4C4CC", insertbackground="#E4E4E7",
                               font=("Consolas", 9), wrap="word", state="disabled", relief="flat",
                               padx=6, pady=4, highlightthickness=0, bd=0)
        ysb = ttk.Scrollbar(lbody, orient="vertical", command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=ysb.set)
        self.txt_log.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")

        # Bottom status bar
        tk.Frame(self.root, bg=G_LINE, height=1).pack(fill="x")
        bar = tk.Frame(self.root, bg=G_HEADER)
        bar.pack(fill="x")
        bar_in = tk.Frame(bar, bg=G_HEADER)
        bar_in.pack(fill="x", padx=18, pady=5)
        admin_ok = is_admin()
        tk.Label(bar_in, text="●", bg=G_HEADER, fg=G_SUCCESS if admin_ok else G_DANGER,
                 font=(FONT, 10)).pack(side="left", padx=(0, 6))
        admin_txt = "Administrator" if admin_ok else "Not administrator"
        tk.Label(bar_in, text=f"{admin_txt}   ·   Backups: {BACKUP_DIR}", bg=G_HEADER, fg=G_MUTED,
                 font=(FONT, 9), anchor="w").pack(side="left")
        tk.Label(bar_in, text=f"v{APP_VERSION}", bg=G_HEADER, fg=G_DIM,
                 font=(FONT, 9)).pack(side="right")


    # ---------------- dialogs / updates ----------------
    def open_guide(self):
        GuideDialog(self)

    def open_about(self, first_run=False, owner=None):
        def on_close():
            if first_run:
                st = load_settings()
                st["about_shown"] = True
                save_settings(st)
                if st.get("auto_update_check", True):
                    self.root.after(900, lambda: self._check_updates_async(manual=False))
        AboutDialog(self, owner=owner, on_close=on_close)

    def _on_startup(self):
        st = load_settings()
        if not st.get("about_shown", False):
            self.open_about(first_run=True)
        elif st.get("auto_update_check", True):
            self.root.after(1200, lambda: self._check_updates_async(manual=False))

    def _check_updates_async(self, manual=False):
        if self._update_checking:
            return
        cached = self._cached_update
        if cached and is_newer(cached.get("tag", ""), APP_VERSION):
            self._show_update_dialog(cached)
            return
        if not manual and self.modal_depth > 0:
            self.root.after(1500, lambda: self._check_updates_async(manual=False))
            return
        self._update_checking = True
        if manual:
            try:
                self.btn_updates.configure(text="Checking…")
            except Exception:
                pass

        result_q = queue.Queue()

        def work():
            try:
                info, err = fetch_latest_release()
            except Exception:
                info, err = None, "offline"
            result_q.put((info, err))

        def poll():
            try:
                info, err = result_q.get_nowait()
            except queue.Empty:
                self.root.after(80, poll)
                return
            self._on_update_result(info, err, manual)

        threading.Thread(target=work, daemon=True).start()
        self.root.after(80, poll)

    def _on_update_result(self, info, err, manual):
        self._update_checking = False
        try:
            self.btn_updates.configure(text="Check updates")
        except Exception:
            pass
        if info is None:
            if manual:
                if err == "not_found":
                    msg = (f"No releases found yet for {update_repo()} on GitHub.\n\n"
                           "After the repository is published and the first release is created, "
                           "the updater will find new versions here.")
                else:
                    msg = "Update check failed — you appear to be offline or GitHub is unreachable."
                messagebox.showinfo("Check updates", msg, parent=self.root)
            return
        if is_newer(info.get("tag", ""), APP_VERSION):
            self._cached_update = info
            try:
                self.btn_updates.configure(text="⬆ Update available")
            except Exception:
                pass
            self._append_log(f"Update available: {info.get('tag')} (you have v{APP_VERSION}).")
            self._show_update_dialog(info)
        elif manual:
            messagebox.showinfo("Check updates",
                                f"You're up to date — v{APP_VERSION} is the latest version.",
                                parent=self.root)

    def _show_update_dialog(self, info):
        if self.modal_depth > 0:
            self.root.after(1200, lambda: self._show_update_dialog(info))
            return
        UpdateDialog(self, info)

    # ---------------- logging / busy ----------------
    def log(self, msg: str):
        self.root.after(0, self._append_log, msg)

    def _append_log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", f"[{ts}] {msg}\n")
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def set_busy(self, busy: bool):
        self.busy = busy
        self.btn_refresh_top.configure(state="disabled" if busy else "normal")
        if busy:
            for b in (self.btn_fix, self.btn_pc, self.btn_xbox, self.btn_backup,
                      self.btn_restore, self.btn_format):
                b.configure(state="disabled")
        else:
            self._update_buttons()

    # ---------------- refresh / selection ----------------
    def refresh(self):
        if self.busy:
            return
        prev_serial = None
        if self.current_key and self.current_key in self.states:
            prev_serial = self.states[self.current_key]["disk"].get("SerialNumber")
        try:
            disks = list_external_disks()
        except Exception as ex:
            self._append_log(f"Error reading disk list: {ex}")
            messagebox.showerror("Error", str(ex), parent=self.root)
            return
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self.states = {}
        self.disk_keys = {}
        self.current_key = None
        for d in disks:
            key = (d.get("SerialNumber") or f"disk{d['Number']}").strip().upper()
            st = inspect_drive(d)
            self.states[key] = st
            mode_txt = "-"
            gpt_txt = "-"
            if not st.get("error"):
                m = st["mbr"].get("mode", "?")
                mode_txt = {"XBOX": "XBOX (99 CC)", "PC": "PC (55 AA)"}.get(m, "UNKNOWN")
                gpt_txt = {"STANDARD": "Standard ✓", "LEGACY": "Legacy (needs Fix)",
                           "MIXED": "Mixed (needs Fix)", "INVALID": "Invalid ✗",
                           "NONE": "None ✗"}.get(st["gpt"].get("state"), st["gpt"].get("state"))
            win_txt = "-"
            if st.get("windows", {}).get("drive_letter"):
                win_txt = f"{st['windows']['drive_letter']}: {st['windows'].get('label','')}"
            iid = self.tree.insert("", "end", values=(
                d["Number"], d.get("FriendlyName", ""), (d.get("SerialNumber") or "").strip(),
                human_size(d.get("Size", 0)), mode_txt, gpt_txt, win_txt))
            self.disk_keys[iid] = key
        rows = self.tree.get_children()
        if rows:
            target = rows[0]
            if prev_serial:
                for iid in rows:
                    k = self.disk_keys[iid]
                    if (self.states[k]["disk"].get("SerialNumber") or "").strip().upper() == prev_serial.strip().upper():
                        target = iid
                        break
            self.tree.selection_set(target)
            self.tree.focus(target)
            self.current_key = self.disk_keys[target]
            self._show_state(self.states[self.current_key])
        else:
            self._show_state(None)
            self._append_log("No external USB drives found.")
        self._update_buttons()

    def _on_select(self, event=None):
        sel = self.tree.selection()
        if not sel:
            return
        key = self.disk_keys.get(sel[0])
        self.current_key = key
        self._show_state(self.states.get(key))
        self._update_buttons()

    def _show_state(self, st):
        if not st:
            for v in self.vars.values():
                v.set("-")
            self.lbl_status.configure(text="No external drive connected", style="Statusgray.TLabel")
            return
        d = st["disk"]
        if st.get("error"):
            self.vars["model"].set(d.get("FriendlyName", "-"))
            self.vars["serial"].set((d.get("SerialNumber") or "-").strip())
            self.vars["disk"].set(str(d.get("Number", "-")))
            self.vars["size"].set(human_size(d.get("Size", 0)))
            for k in ("mode", "dsig", "gpt", "ecrc", "hdr", "ntfs", "win", "part"):
                self.vars[k].set("-")
            self.lbl_status.configure(text=f"Error reading drive: {st['error']}", style="Statusred.TLabel")
            return
        m = st["mbr"]
        g = st["gpt"]
        n = st["ntfs"]
        w = st["windows"]
        self.vars["model"].set(d.get("FriendlyName", "-"))
        self.vars["serial"].set((d.get("SerialNumber") or "-").strip())
        self.vars["disk"].set(f"{d.get('Number')}  ({d.get('BusType')})")
        self.vars["size"].set(human_size(d.get("Size", 0)))
        self.vars["mode"].set(f"{m.get('boot_hex')} → {'XBOX' if m.get('mode') == 'XBOX' else ('PC' if m.get('mode') == 'PC' else 'UNKNOWN')}")
        self.vars["dsig"].set(f"{m.get('disk_sig_hex')} {'✓' if m.get('disk_sig_ok') else '✗ (must be 12 34 56 78)'}")
        gmap = {"STANDARD": "Standard ✓", "LEGACY": "Xbox Legacy (needs Fix)", "MIXED": "Mixed (needs Fix)",
                "INVALID": "Invalid ✗", "NONE": "Missing ✗"}
        self.vars["gpt"].set(gmap.get(g.get("state"), str(g.get("state"))))
        pk = g.get("primary_entries_crc")
        bk = g.get("backup_entries_crc")
        self.vars["ecrc"].set(f"Primary: {pk} / Backup: {bk}")
        hdr = f"{'OK ✓' if g.get('primary_valid') else 'BAD ✗'} / {'OK ✓' if g.get('backup_valid') else 'BAD ✗'}"
        self.vars["hdr"].set(hdr)
        if n.get("found"):
            nt = f"{'✓' if n.get('ok') else '✗'} {n.get('label') or '(no label)'} — NTFS"
        else:
            nt = "not found"
        self.vars["ntfs"].set(nt)
        self.vars["win"].set(f"{w['drive_letter']}: {w.get('label','')} ({w.get('file_system','')})" if w.get("mounted") else "Not mounted")
        parts = g.get("partitions") or []
        if parts:
            p0 = parts[0]
            self.vars["part"].set(f"{len(parts)} partition(s) — starts LBA {p0['first']} — {human_size(p0['size'])}")
        else:
            self.vars["part"].set("-")
        overall = st.get("overall")
        mapping = {
            "XBOX_READY": ("Ready for Xbox ✓  (plug the drive into the console)", "Statusgreen.TLabel"),
            "PC_READY": (f"Ready in Windows ✓  — drive {w.get('drive_letter','')}: in Explorer", "Statusblue.TLabel"),
            "PC_NOT_MOUNTED": ("PC mode, but not mounted in Windows yet — click Refresh or assign a drive letter", "Statusamber.TLabel"),
            "NEEDS_GPT_FIX": ("Legacy Xbox GPT — click 'Fix GPT' so both PC and Xbox work", "Statusamber.TLabel"),
            "GPT_INVALID": ("GPT is not valid — restore a backup or format the drive", "Statusred.TLabel"),
            "NOT_XBOX": ("Missing Xbox disk signature (12 34 56 78) — this tool only works with Xbox drives", "Statusamber.TLabel"),
            "UNKNOWN_MODE": ("Unknown boot mode", "Statusamber.TLabel"),
        }
        txt, sty = mapping.get(overall, ("Unknown state", "Statusgray.TLabel"))
        self.lbl_status.configure(text=txt, style=sty)

    def _current_state(self):
        if not self.current_key:
            return None
        return self.states.get(self.current_key)

    def _update_buttons(self):
        if self.busy:
            return
        st = self._current_state()
        def dis(b): b.state(["disabled"])
        def en(b): b.state(["!disabled"])
        if not st:
            for b in (self.btn_fix, self.btn_pc, self.btn_xbox, self.btn_backup,
                      self.btn_restore, self.btn_format):
                dis(b)
            return
        if st.get("error"):
            for b in (self.btn_fix, self.btn_pc, self.btn_xbox, self.btn_backup, self.btn_format):
                dis(b)
            en(self.btn_restore)
            return
        g = st["gpt"]
        mbr = st["mbr"]
        # Fix GPT
        if g.get("fixable"):
            en(self.btn_fix)
        else:
            dis(self.btn_fix)
        # Switch modes
        if mbr.get("disk_sig_ok") and g.get("primary_valid"):
            en(self.btn_pc)
            en(self.btn_xbox)
        else:
            dis(self.btn_pc)
            dis(self.btn_xbox)
        en(self.btn_backup)
        en(self.btn_restore)
        en(self.btn_format)

    # ---------------- background task helper ----------------
    def _run_bg(self, label: str, fn, on_done):
        if self.busy:
            return
        self.set_busy(True)
        self._append_log(f"— Start: {label}")
        def worker():
            try:
                result = fn(self.log)
                err = None
            except Exception as ex:
                result = None
                err = str(ex)
            def finish():
                self.set_busy(False)
                if err:
                    self._append_log(f"Error: {err}")
                    messagebox.showerror("Error", err, parent=self.root)
                else:
                    if result:
                        self._append_log(str(result).replace("\n", " | "))
                self.refresh()
                if on_done and not err:
                    on_done(result)
            self.root.after(0, finish)
        threading.Thread(target=worker, daemon=True).start()

    # ---------------- action handlers ----------------
    def on_fix_gpt(self):
        st = self._current_state()
        if not st or st.get("error"):
            return
        serial = (st["disk"].get("SerialNumber") or "").strip()
        model = st["disk"].get("FriendlyName", "")
        if not messagebox.askyesno("Fix GPT",
                                   f"Normalize GPT on drive '{model}' (serial {serial})?\n\n"
                                   "• Only the primary and backup GPT header CRCs are corrected.\n"
                                   "• Partition entries and NTFS data are not touched.\n"
                                   "• Sector backups are created before any change.\n\nContinue?",
                                   parent=self.root):
            return
        self._run_bg("Fix GPT (standard CRC)", lambda log: action_fix_gpt(serial, log),
                     lambda res: messagebox.showinfo("Fix GPT", res, parent=self.root))

    def on_switch_pc(self):
        st = self._current_state()
        if not st or st.get("error"):
            return
        serial = (st["disk"].get("SerialNumber") or "").strip()
        model = st["disk"].get("FriendlyName", "")
        gstate = st["gpt"].get("state")
        fix_gpt = False
        if gstate in ("LEGACY", "MIXED"):
            ans = messagebox.askyesno("Fix GPT + Switch to PC",
                                      "This drive has a legacy Xbox GPT that Windows cannot read.\n"
                                      "Normalize the GPT together with switching to PC mode?\n\n"
                                      "(Recommended: Yes — data is not touched and a backup is created)",
                                      parent=self.root)
            if not ans:
                messagebox.showinfo("PC Mode", "GPT must be normalized before Windows can read this drive. Operation cancelled.",
                                    parent=self.root)
                return
            fix_gpt = True
        msg = (f"Switch drive '{model}' from Xbox mode to PC mode?\n\n"
               "• The drive will appear in Windows Explorer.\n"
               "• The console will not recognize it until you switch back to Xbox mode.\n"
               "• No data is erased and the current bytes are backed up.\n\nContinue?")
        if not messagebox.askyesno("Switch to PC Mode", msg, parent=self.root):
            return
        self._run_bg("Switch to PC Mode",
                     lambda log: action_switch_mode(serial, "PC", fix_gpt, log),
                     lambda res: messagebox.showinfo("PC Mode", res, parent=self.root))

    def on_switch_xbox(self):
        st = self._current_state()
        if not st or st.get("error"):
            return
        serial = (st["disk"].get("SerialNumber") or "").strip()
        model = st["disk"].get("FriendlyName", "")
        gstate = st["gpt"].get("state")
        fix_gpt = False
        if gstate in ("LEGACY", "MIXED"):
            ans = messagebox.askyesno("Fix GPT + Switch to Xbox",
                                      "This drive has a legacy Xbox GPT (likely why the console did not recognize it).\n"
                                      "Normalize the GPT together with switching to Xbox mode?\n\n"
                                      "(Recommended: Yes — data is not touched and a backup is created)",
                                      parent=self.root)
            if ans:
                fix_gpt = True
        msg = (f"Switch drive '{model}' to Xbox mode?\n\n"
               "• The drive will be unmounted from Windows and disappear from Explorer.\n"
               "• Then disconnect it from the PC and plug it into the console.\n"
               "• If the console asks to format, NEVER confirm.\n"
               "• No data is erased and the current bytes are backed up.\n\nContinue?")
        if not messagebox.askyesno("Switch to Xbox Mode", msg, parent=self.root):
            return
        self._run_bg("Switch to Xbox Mode",
                     lambda log: action_switch_mode(serial, "XBOX", fix_gpt, log),
                     lambda res: messagebox.showinfo("Xbox Mode", res, parent=self.root))

    def on_backup_now(self):
        st = self._current_state()
        if not st or st.get("error"):
            return
        serial = (st["disk"].get("SerialNumber") or "").strip()
        def task(log):
            disk = require_external(serial)
            st2 = inspect_drive(disk)
            folder = create_backup(disk, "manual", st2 if not st2.get("error") else None)
            log(f"Backup saved to {folder}.")
            return f"Backup saved successfully:\n{folder}"
        self._run_bg("Backup", task, lambda res: messagebox.showinfo("Backup", res, parent=self.root))

    def on_open_restore(self):
        BackupDialog(self, self._restore_from_folder)

    def _restore_from_folder(self, folder):
        st = self._current_state()
        if not st:
            messagebox.showinfo("Restore", "Select the target drive first.", parent=self.root)
            return
        serial = (st["disk"].get("SerialNumber") or "").strip()
        meta_p = Path(folder) / "meta.json"
        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8-sig"))
        except Exception as ex:
            messagebox.showerror("Restore", f"Failed to read backup metadata: {ex}", parent=self.root)
            return
        if (meta.get("serial") or "").strip().upper() != serial.upper():
            messagebox.showerror("Restore",
                                 f"This backup belongs to serial '{meta.get('serial')}', but the selected drive has serial '{serial}'.",
                                 parent=self.root)
            return
        if not messagebox.askyesno("Confirm Restore",
                                   f"Restore the MBR/GPT sectors of this drive from the backup below?\n\n"
                                   f"Date: {meta.get('created')}\nReason: {meta.get('reason')}\n"
                                   f"Backup boot mode: {meta.get('mbr_boot_sig')} | GPT: {meta.get('gpt_state')}\n\n"
                                   "The current state is NOT backed up automatically; are you sure?",
                                   parent=self.root):
            return
        self._run_bg("Restore Backup", lambda log: action_restore_backup(serial, folder, log),
                     lambda res: messagebox.showinfo("Restore", res, parent=self.root))

    def on_format_xbox(self):
        st = self._current_state()
        if not st:
            return
        serial = (st["disk"].get("SerialNumber") or "").strip()
        model = st["disk"].get("FriendlyName", "")
        if not messagebox.askyesno("⚠ Format Warning",
                                   f"ALL data on drive '{model}' (serial {serial}) will be erased!\n\n"
                                   "This cannot be undone. Continue?",
                                   icon="warning", default="no", parent=self.root):
            return
        typed = simpledialog.askstring("Final Format Confirmation",
                                       f"To confirm, type the drive serial exactly:\n{serial}",
                                       parent=self.root)
        if typed is None:
            return
        if typed.strip().upper() != serial.upper():
            messagebox.showinfo("Format", "Serial did not match; format cancelled.", parent=self.root)
            return
        self._run_bg("Format Standard Xbox",
                     lambda log: action_format_xbox(serial, log),
                     lambda res: messagebox.showinfo("Format Xbox", res, parent=self.root))


# ----------------------------------------------------------------------------
def main():
    root = tk.Tk()
    if not is_admin():
        root.withdraw()
        messagebox.showerror(
            "Xbox Drive Manager",
            "This program needs Administrator access to read/write raw disk sectors.\n\n"
            "Run it via 'Xbox Drive Manager.bat' (a UAC prompt will appear) "
            "or run the Python script as administrator.")
        root.destroy()
        return
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    app = App(root)
    root.after(300, app._on_startup)
    root.mainloop()


if __name__ == "__main__":
    main()
