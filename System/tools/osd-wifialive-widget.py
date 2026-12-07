#!/usr/bin/python3
"""osd-wifialive-widget.py - deploy and maintain the "Wi-Fi Alive" OSD toggle.

Keeps two things in shape so the toggle survives firmware updates that
restore the rootfs:

  1. the toggle package itself:
       /usr/trimui/osd/widgets/toggle_wifialive/{config.json,icons,set.sh,
       update.sh}  - copied from /mnt/SDCARD/System/tools/toggle_wifialive/
       whenever missing or different.
  2. the drop-down menu order in /usr/trimui/osd/osdlayout.json:
       com.trimui.osd.toggle.wifialive must be the LAST widgetlist entry.

Why last: trimui_osdd packs the widgetlist first-fit into an 8x4 grid
(osd_layout_find_gird_start, one cell per 1x1, rows 8 cells apart), so the
final 1x1 toggle lands in the bottom-right cell (row 3, col 7) while the
stock top-right 2x2 toggle block stays BT / WiFi / LED / Motor.  (v1 of
this setup inserted the entry after wifienable, which pushed the rumble
toggle out of the top block - this version restores the stock order.)

Also seeds /tmp/trimui_osd/toggle_wifialive/status so the icon paints the
correct state before update.sh first runs, and restarts trimui_osdd only
when something actually changed (it reads the layout only at startup).

A still-stock layout is backed up once to
/mnt/UDISK/.tg5050-setup/backups/osdlayout.json.orig.  Output is JSON:
{"status": "installed" | "already-installed", ...}.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC = Path("/mnt/SDCARD/System/tools/toggle_wifialive")
WIDGET_DIR = Path("/usr/trimui/osd/widgets/toggle_wifialive")
LAYOUT = Path("/usr/trimui/osd/osdlayout.json")
BACKUP = Path("/mnt/UDISK/.tg5050-setup/backups/osdlayout.json.orig")
STATE = Path("/mnt/UDISK/.tg5050-setup/osd-wifialive-widget.json")
PKG = "com.trimui.osd.toggle.wifialive"
FLAG = Path("/mnt/UDISK/.tg5050-setup/wifi-alive")
STATUS = Path("/tmp/trimui_osd/toggle_wifialive/status")

WIDGET_FILES = ("config.json", "icon-wifi-alive-on.png",
                "icon-wifi-alive-off.png", "set.sh", "update.sh")
EXEC_FILES = {"set.sh", "update.sh"}


def atomic_write(path, data, mode):
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.fchmod(f.fileno(), mode)
        os.replace(name, str(path))
    finally:
        if os.path.exists(name):
            os.unlink(name)


def sync_widget():
    """Copy SRC files into WIDGET_DIR when missing/different. Returns #changed
    or -1 when the source package is unavailable (no SD card)."""
    if not SRC.is_dir():
        return -1
    changed = 0
    for name in WIDGET_FILES:
        src = SRC / name
        if not src.is_file():
            return -1
        data = src.read_bytes()
        mode = 0o755 if name in EXEC_FILES else 0o644
        dst = WIDGET_DIR / name
        if dst.is_file() and dst.read_bytes() == data \
                and dst.stat().st_mode & 0o777 == mode:
            continue
        WIDGET_DIR.mkdir(parents=True, exist_ok=True)
        atomic_write(dst, data, mode)
        changed += 1
    return changed


def fix_layout():
    """Ensure PKG is present exactly once, as the LAST widgetlist entry.
    Returns (changed, error)."""
    try:
        text = LAYOUT.read_text()
        cfg = json.loads(text)
    except (OSError, ValueError) as e:
        return False, "layout unreadable: %s" % e
    wl = cfg.get("widgetlist")
    if not isinstance(wl, list):
        return False, "widgetlist missing in %s" % LAYOUT

    has_pkg = any(isinstance(e, dict) and e.get("package") == PKG for e in wl)
    # one-time backup of a still-stock layout (no wifialive entry yet)
    if not has_pkg and not BACKUP.exists():
        try:
            BACKUP.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(BACKUP, text.encode(), 0o600)
        except OSError:
            pass

    new_wl = [e for e in wl if isinstance(e, dict) and e.get("package") != PKG]
    new_wl.append({"package": PKG})
    if new_wl == wl:
        return False, None
    cfg["widgetlist"] = new_wl
    try:
        mode = LAYOUT.stat().st_mode & 0o777 or 0o644
        atomic_write(LAYOUT, (json.dumps(cfg, indent=4) + "\n").encode(), mode)
    except OSError as e:
        return False, "layout write failed: %s" % e
    return True, None


def refresh_status():
    """Seed the toggle status file (icon state) from the persistent flag."""
    try:
        STATUS.parent.mkdir(parents=True, exist_ok=True)
        STATUS.write_text("1\n" if FLAG.exists() else "0\n")
    except OSError:
        pass


def osdd_running():
    return subprocess.run(["pgrep", "trimui_osdd"],
                          stdout=subprocess.DEVNULL).returncode == 0


def restart_osdd():
    """Restart trimui_osdd the way runtrimui.sh launches it.

    SIGKILL is required: the daemon ignores SIGTERM, and a leftover
    instance keeps the OSD layer/input, so a plain killall would only
    create a useless duplicate (runtrimui.sh uses -9 for the same reason).
    """
    subprocess.run(["killall", "-9", "trimui_osdd"], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    for _ in range(40):
        if not osdd_running():
            break
        time.sleep(0.05)
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = "/usr/trimui/lib"
    env["HOME"] = "/mnt/UDISK"
    env["PATH"] = "/usr/trimui/bin:/sbin:/usr/sbin:/bin:/usr/bin"
    subprocess.Popen(["/usr/trimui/osd/trimui_osdd"], cwd="/usr/trimui/osd",
                     env=env, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    time.sleep(0.4)
    return osdd_running()


def main():
    n = sync_widget()
    if n < 0:
        print(json.dumps({"status": "missing-source", "detail": str(SRC)}))
        return 1
    layout_changed, err = fix_layout()
    if err:
        print(json.dumps({"status": "error", "detail": err}))
        return 1
    refresh_status()

    changed = bool(n) or layout_changed
    restarted = restart_osdd() if (changed or not osdd_running()) else False
    report = {"status": "installed" if changed else "already-installed",
              "widget_files_changed": n, "layout_changed": layout_changed,
              "osdd_restarted": restarted, "osdd_running": osdd_running()}
    try:
        prev = json.loads(STATE.read_text()) if STATE.exists() else {}
        if prev != report:
            atomic_write(STATE, (json.dumps(report, indent=2) + "\n").encode(),
                         0o600)
    except (OSError, ValueError):
        pass
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
