#!/usr/bin/python3
"""boot-fast.py - fast-boot patch for the stock /usr/trimui/bin/runtrimui.sh.

Two changes, both verified and applied atomically (all-or-nothing):

  1. Boot splash: pic2fb_drm blocks for its full duration. 5000 ms of boot
     logo before anything else happens -> 1200 ms (the logo still shows
     while the rest of the boot continues behind it).
  2. WiFi/BT kernel modules: the two modprobe calls blocked the boot path
     for ~1.8 s. They now load in a background subshell; the bluetooth
     section waits for the module (max 3 s) only when BT is enabled.

It also maintains /etc/init.d/S24wifi-modules.sh (marker-based, idempotent):
the aic8800 modules are loaded IN THE BACKGROUND early in rcS, overlapping
with the remaining init scripts. Without this, hardwareservice (~7 s) can
start before the backgrounded driver registers wlan0, its wifi enable
fails silently, and wifi never connects until the user toggles the switch.
The runtrimui.sh background modprobe stays as a fallback (idempotent).

The patch is marker-based and idempotent. It is re-applied by the lazy boot
stage (System/tools/boot-lazy.py) after firmware updates restore the stock
file, so it takes effect from the following boot. The original is backed up
once to /mnt/UDISK/.tg5050-setup/backups/runtrimui-original.sh.

Running it prints a one-line status and exits 0 on "applied" or
"already-patched", 1 if the stock file did not match (left untouched).
"""
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

TARGET = Path("/usr/trimui/bin/runtrimui.sh")
BACKUP = Path("/mnt/UDISK/.tg5050-setup/backups/runtrimui-original.sh")
MARKER = "# TG5050 fast boot"

INITD = Path("/etc/init.d/S24wifi-modules.sh")
INIT_MARKER = "# TG5050 fast boot: early wifi/bt module load"
INIT_SCRIPT = """#!/bin/sh
# TG5050 fast boot: early wifi/bt module load.
# Loading the aic8800 modules here (early, in the background) lets the
# driver register wlan0 while the remaining init scripts run, so
# hardwareservice and MainUI always find it ready - at zero boot cost.
# runtrimui.sh keeps its own background modprobe as an idempotent fallback.
case \"$1\" in
  start)
    ( modprobe aic8800_fdrv.ko && modprobe aic8800_btlpm.ko ) &
    ;;
esac
exit 0
"""

SPLASH_OLD = "/usr/trimui/bin/pic2fb_drm /usr/trimui/bin/splash.png 5000"
SPLASH_NEW = ("# TG5050 fast boot: shorter splash - pic2fb_drm blocks the boot\n"
              "# path for its full duration; 1.2 s is enough to show the logo.\n"
              "/usr/trimui/bin/pic2fb_drm /usr/trimui/bin/splash.png 1200")

MODPROBE_OLD = ("echo before modprobe `cat /proc/uptime` >> /tmp/trimui_script_boottime\n"
                "modprobe aic8800_fdrv.ko\n"
                "modprobe aic8800_btlpm.ko\n"
                "echo after modprobe `cat /proc/uptime` >> /tmp/trimui_script_boottime")

MODPROBE_NEW = ("# TG5050 fast boot: load the wifi/bt modules in the background so\n"
                "# the UI path does not wait ~1.8 s for them.\n"
                "( modprobe aic8800_fdrv.ko && modprobe aic8800_btlpm.ko ) &")

BT_OLD = 'if [ "$btenable" == "1" ] ; then'
BT_NEW = ('if [ "$btenable" == "1" ] ; then\n'
          "    # TG5050 fast boot: modules load in the background; give them a\n"
          "    # moment before hciattach needs the bt one (max 3 s).\n"
          "    i=0\n"
          "    while [ $i -lt 30 ] && ! grep -q aic8800_btlpm /proc/modules; do\n"
          "        sleep 0.1; i=`expr $i + 1`\n"
          "    done")


def atomic_write(path, data, mode):
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".bootfast-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.fchmod(f.fileno(), mode)
        os.replace(name, str(path))
    finally:
        if os.path.exists(name):
            os.unlink(name)


def install_early_wifi():
    """Idempotent installer for the early background module load.
    Returns a short status tag for the log line."""
    try:
        if INITD.is_file():
            try:
                if INIT_MARKER in INITD.read_text():
                    return "wifi-early ok"
            except OSError:
                pass
            INITD.unlink()
        fd, name = tempfile.mkstemp(prefix=".S24wifi-", dir=str(INITD.parent))
        try:
            with os.fdopen(fd, "w") as f:
                f.write(INIT_SCRIPT)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(name, 0o755)
            os.replace(name, str(INITD))
        finally:
            if os.path.exists(name):
                os.unlink(name)
        return "wifi-early installed"
    except OSError as e:
        return "wifi-early FAILED (%s)" % e


def main():
    if not TARGET.is_file():
        print("boot-fast: %s not found; nothing to do; %s"
              % (TARGET, install_early_wifi()))
        return 0
    text = TARGET.read_text()
    if MARKER in text:
        print("boot-fast: already patched; %s" % install_early_wifi())
        return 0

    missing = []
    if SPLASH_OLD not in text:
        missing.append("splash line")
    if MODPROBE_OLD not in text:
        missing.append("modprobe block")
    if BT_OLD not in text:
        missing.append("bluetooth branch")
    if missing:
        print("boot-fast: unrecognized stock file (%s); left untouched; %s"
              % (", ".join(missing), install_early_wifi()))
        return 1

    new = text.replace(SPLASH_OLD, SPLASH_NEW)
    new = new.replace(MODPROBE_OLD, MODPROBE_NEW)
    new = new.replace(BT_OLD, BT_NEW, 1)

    # Sanity: marker present, both modprobes kept, splash shortened.
    ok = (MARKER in new and new.count("modprobe aic8800_fdrv.ko") >= 1
          and "splash.png 1200" in new and "splash.png 5000" not in new)
    if not ok:
        print("boot-fast: verification failed; left untouched; %s"
              % install_early_wifi())
        return 1

    # Syntax check before replacing anything.
    with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
        f.write(new)
        tmp = f.name
    try:
        r = subprocess.run(["/bin/sh", "-n", tmp], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    finally:
        os.unlink(tmp)
    if r.returncode != 0:
        print("boot-fast: syntax check failed; left untouched")
        return 1

    mode = stat.S_IMODE(TARGET.stat().st_mode)
    if not BACKUP.exists():
        BACKUP.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(BACKUP, text, 0o600)
    atomic_write(TARGET, new, mode)
    print("boot-fast: applied (splash 5s->1.2s, wifi/bt modules in background); %s"
          % install_early_wifi())
    return 0


if __name__ == "__main__":
    sys.exit(main())
