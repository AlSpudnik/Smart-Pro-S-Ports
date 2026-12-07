#!/usr/bin/python3
"""keymon-wifi-alive.py - make the TG5050 standby keep the network alive.

Stock keymon standby sequence (display off after timeout, or power key):
  dim -> LCD off -> touch /tmp/system_suspend -> ifconfig wlan0 down ->
  killall wpa_supplicant/udhcpc -> (10 s) -> echo mem > /sys/power/state
keymon already knows /tmp/stay_alive ("don't deep-suspend", used by
musicserver for background playback), but the network teardown happens
BEFORE that check, so SSH/SFTP/downloads still die when the screen turns
off.

This patch makes the network teardown conditional on /tmp/stay_alive in
both LCD-off paths, leaving everything else stock:

  Cave B (timeout path):  at 0x4fcc, before "ifconfig wlan0 down", branch
     to a stub that reads the loop's cached access("/tmp/stay_alive")
     result ([sp,#0x64]); when the file exists it skips the teardown
     (ifconfig down / wpa kill / udhcpc kill / 1 s sleep) and loops on.
  Cave D (power-key path): at 0x2e78, the existing "stay_alive exists"
     branch is redirected to a stub that finishes the LCD-off actions
     (backlight off, LED off) and skips the network teardown + touch.

Stub space: the zero gap 0x12c78..0x139b0 between .eh_frame and
.init_array. The first PT_LOAD is extended (filesz/memsz 0x12c78 ->
0x139b0) so the gap becomes mapped+executable. No code is overwritten
except the two branch instructions at the patch sites.

Everything is version-guarded: the stock bytes at every touch point are
verified before anything is modified; an already-patched keymon is
recognized structurally. The original binary is backed up once to
/mnt/UDISK/.tg5050-setup/backups/keymon-original.

After patching, keymon is restarted so the change is live immediately
(runtrimui.sh re-checks it via runifnecessary, so no double start).
"""
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TARGET = Path("/usr/trimui/bin/keymon")
BACKUP = Path("/mnt/UDISK/.tg5050-setup/backups/keymon-original")
STATE = Path("/mnt/UDISK/.tg5050-setup/keymon-wifi-alive.json")

# --- addresses (file offset == vaddr: identity-mapped first LOAD) ---
CAVE_B = 0x12C80            # timeout-path stub
CAVE_D = 0x12CA0            # power-key-path stub
SITE_B = 0x4FCC             # adrp x0, "ifconfig wlan0 down" (timeout path)
SITE_D = 0x2E78             # cbz w0, 0x2e84 (power-key path)
PHDR_TYPE = 0xB0            # phdr[2].p_type (PT_LOAD, first RX LOAD)
PHDR1_FILESZ = 0xD0         # phdr[2].p_filesz file offset
PHDR1_MEMSZ = 0xD8          # phdr[2].p_memsz file offset
SEG_END = 0x139B0           # extended first-LOAD end (file == vaddr)
RODATA_PAGE = 0xE000        # .rodata page for adrp
STR_IFCONFIG_DOWN = 0xA18   # "ifconfig wlan0 down"
PLT_SYSTEM = 0x2310         # system() PLT stub
LCD_BACKLIGHT_OFF = 0x7250  # keymon helper: backlight off
LED_MODE_OFF = 0x6DC0       # keymon helper: LED mode
SKIP_B = 0x5024             # timeout path: loop continuation
SKIP_D = 0x2EEC             # power-key path: loop continuation
CONT_B = 0x4FD8             # timeout path: teardown continuation
SP_STAY_ALIVE = 0x64        # [sp,#0x64] = cached access(stay_alive) result


# --- encoders (aarch64) ---
def b(src, dst):
    return 0x14000000 | (((dst - src) >> 2) & 0x3FFFFFF)


def bl(src, dst):
    return 0x94000000 | (((dst - src) >> 2) & 0x3FFFFFF)


def cbz(src, dst, reg=0):
    return 0x34000000 | ((((dst - src) >> 2) & 0x7FFFF) << 5) | reg


def cbnz(src, dst, reg=0):
    return 0x35000000 | ((((dst - src) >> 2) & 0x7FFFF) << 5) | reg


def adrp_x0(pc, page):
    imm = (page - (pc & ~0xFFF)) >> 12
    immlo = imm & 3
    immhi = (imm >> 2) & 0x7FFFF
    return 0x90000000 | (immlo << 29) | (immhi << 5)


def add_x0_imm12(imm12):
    return 0x91000000 | (imm12 << 10)


def movz_w0(v):
    return 0x52800000 | (v << 5)


def ldr_w0_sp(off):
    assert off % 4 == 0
    return 0xB9400000 | ((off // 4) << 10) | (31 << 5) | 0


def cave_b_code():
    """Timeout-path stub @ CAVE_B."""
    return [
        ldr_w0_sp(SP_STAY_ALIVE),            # w0 = access(stay_alive) result
        cbz(CAVE_B + 4, CAVE_B + 0x18),      # exists -> skip teardown
        adrp_x0(CAVE_B + 8, RODATA_PAGE),    # "ifconfig wlan0 down"
        add_x0_imm12(STR_IFCONFIG_DOWN),
        bl(CAVE_B + 0x10, PLT_SYSTEM),       # system("ifconfig wlan0 down")
        b(CAVE_B + 0x14, CONT_B),            # continue stock teardown
        b(CAVE_B + 0x18, SKIP_B),            # (skip target) loop on
    ]


def cave_d_code():
    """Power-key-path stub @ CAVE_D (entered when stay_alive exists)."""
    return [
        movz_w0(0),
        bl(CAVE_D + 0x04, LCD_BACKLIGHT_OFF),  # backlight off
        movz_w0(5),
        bl(CAVE_D + 0x0C, LED_MODE_OFF),       # LED off
        b(CAVE_D + 0x10, SKIP_D),              # skip teardown, loop on
    ]


def words_to_bytes(words):
    return b"".join(w.to_bytes(4, "little") for w in words)


def expected_cave_bytes():
    return (words_to_bytes(cave_b_code()), words_to_bytes(cave_d_code()))


def read_word(data, off):
    return int.from_bytes(data[off:off + 4], "little")


def verify_stock(data):
    """Byte-verify every stock anchor before patching. Returns error or None."""
    checks = [
        (SITE_B, adrp_x0(SITE_B, RODATA_PAGE), "site B adrp"),
        (SITE_B + 4, add_x0_imm12(STR_IFCONFIG_DOWN), "site B add (ifconfig str)"),
        (SITE_B - 0x20, add_x0_imm12(0x9F8), "touch str add"),
        (SITE_B - 0x24, adrp_x0(SITE_B - 0x24, RODATA_PAGE), "touch str adrp"),
        (SITE_D, 0x34000060, "site D cbz w0, +3"),
        (SITE_D + 0x1C, adrp_x0(SITE_D + 0x1C, RODATA_PAGE), "site D adrp"),
        (SITE_D + 0x20, add_x0_imm12(STR_IFCONFIG_DOWN), "site D add"),
        (PHDR_TYPE, 1, "phdr[2] is PT_LOAD"),
        (PHDR1_FILESZ, 0x12C78, "phdr p_filesz"),
        (PHDR1_MEMSZ, 0x12C78, "phdr p_memsz"),
    ]
    for off, want, what in checks:
        got = read_word(data, off)
        if got != want:
            return "stock anchor mismatch at %#x (%s): %#x != %#x" % (off, what, got, want)
    if data[0x12C78:0x12C78 + 0x60].strip(b"\x00"):
        return "cave area is not zero padding"
    return None


def is_patched(data):
    """Structural already-patched check."""
    cave_b, cave_d = expected_cave_bytes()
    return (read_word(data, SITE_B) == b(SITE_B, CAVE_B)
            and read_word(data, SITE_D) == cbz(SITE_D, CAVE_D)
            and read_word(data, PHDR1_FILESZ) == SEG_END
            and data[CAVE_B:CAVE_B + len(cave_b)] == cave_b
            and data[CAVE_D:CAVE_D + len(cave_d)] == cave_d)


def apply(data):
    err = verify_stock(data)
    if err:
        return None, err
    result = bytearray(data)
    cave_b, cave_d = expected_cave_bytes()
    result[SITE_B:SITE_B + 4] = b(SITE_B, CAVE_B).to_bytes(4, "little")
    result[SITE_D:SITE_D + 4] = cbz(SITE_D, CAVE_D).to_bytes(4, "little")
    result[PHDR1_FILESZ:PHDR1_FILESZ + 4] = SEG_END.to_bytes(4, "little")
    result[PHDR1_MEMSZ:PHDR1_MEMSZ + 4] = SEG_END.to_bytes(4, "little")
    result[CAVE_B:CAVE_B + len(cave_b)] = cave_b
    result[CAVE_D:CAVE_D + len(cave_d)] = cave_d
    return bytes(result), None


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


def keymon_env():
    """Environment matching how runtrimui.sh launches keymon."""
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = "/usr/trimui/lib"
    env["HOME"] = "/mnt/UDISK"
    env["PATH"] = "/usr/trimui/bin:" + env.get("PATH", "/sbin:/usr/sbin:/bin:/usr/bin")
    return env


def keymon_running():
    return subprocess.run(["pgrep", "keymon"], stdout=subprocess.DEVNULL).returncode == 0


def restart_keymon():
    subprocess.run(["killall", "keymon"], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    for _ in range(20):
        if not keymon_running():
            break
        time.sleep(0.05)
    subprocess.Popen([str(TARGET)], cwd=str(TARGET.parent), env=keymon_env(),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    time.sleep(0.3)
    return keymon_running()


def main():
    if not TARGET.is_file():
        print(json.dumps({"status": "missing", "detail": str(TARGET)}))
        return 1
    data = TARGET.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    if is_patched(data):
        report = {"status": "already-patched", "sha256": sha}
        if not keymon_running():
            report["keymon_restarted"] = restart_keymon()
        try:
            prev = json.loads(STATE.read_text()) if STATE.exists() else {}
            if prev != report:
                atomic_write(STATE, (json.dumps(report, indent=2) + "\n").encode(), 0o600)
        except (OSError, ValueError):
            pass
        print(json.dumps(report))
        return 0

    patched, err = apply(data)
    if patched is None:
        report = {"status": "unsupported-version", "detail": err, "sha256": sha}
        print(json.dumps(report))
        return 1

    # sanity: diffs confined to the expected regions
    allowed = [(PHDR1_FILESZ, PHDR1_FILESZ + 4), (PHDR1_MEMSZ, PHDR1_MEMSZ + 4),
               (SITE_D, SITE_D + 4), (SITE_B, SITE_B + 4),
               (CAVE_B, CAVE_B + 28), (CAVE_D, CAVE_D + 20)]
    bad = [i for i in range(len(data))
           if data[i] != patched[i] and not any(a <= i < b for a, b in allowed)]
    if bad:
        print(json.dumps({"status": "verification-failed",
                          "detail": "unexpected diff at %#x" % bad[0]}))
        return 1

    BACKUP.parent.mkdir(parents=True, exist_ok=True)
    if not BACKUP.exists():
        atomic_write(BACKUP, data, 0o600)
    mode = stat.S_IMODE(TARGET.stat().st_mode)
    atomic_write(TARGET, patched, mode)

    ok = restart_keymon()
    report = {"status": "installed", "original_sha256": sha,
              "patched_sha256": hashlib.sha256(patched).hexdigest(),
              "keymon_running": bool(ok), "backup": str(BACKUP)}
    atomic_write(STATE, (json.dumps(report, indent=2) + "\n").encode(), 0o600)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
