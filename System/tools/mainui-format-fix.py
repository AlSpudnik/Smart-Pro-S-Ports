# SPDX-License-Identifier: MIT
"""Version-guarded TG5050 MainUI ROM-format and optional-artwork repair.

A binary is recognized as ALREADY FIXED (no changes made) when either
  - its sha256 is plan['patched_sha256'] or appears in
    plan['known_patched_sha256'], or
  - byte verification: every patch site already contains the fixed 'after'
    bytes at the recorded offset, so firmware updates that keep the fixes
    are recognized automatically.
A binary is PATCHED only when its sha256 equals plan['original_sha256']
exactly. Any other binary is left untouched (status 'unsupported-version').

The state file in /mnt/UDISK/.tg5050-setup/ is refreshed only when the
recorded hash changes, to avoid needless writes on every boot.
"""
from pathlib import Path
import hashlib, json, os, stat, tempfile

SD = Path('/mnt/SDCARD')
UDISK = Path('/mnt/UDISK')
TARGET = Path('/usr/trimui/bin/MainUI')
PLAN = SD / 'System/resources/mainui-format-fix.json'
STATE = UDISK / '.tg5050-setup/mainui-format-fix.json'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify_fixed(data, plan):
    """True when every patch site already holds the fixed bytes."""
    for p in plan['patches']:
        after = bytes.fromhex(p['after'])
        if data[p['offset']:p['offset'] + len(after)] != after:
            return False
    return True


def patched(data, plan):
    if digest(data) == plan['patched_sha256']:
        return data
    if digest(data) != plan['original_sha256']:
        raise ValueError('Unrecognized MainUI version; original kept')
    result = bytearray(data)
    for p in plan['patches']:
        off = p['offset']
        before = bytes.fromhex(p['before'])
        after = bytes.fromhex(p['after'])
        if len(before) != len(after) or result[off:off + len(before)] != before:
            raise ValueError('Patch bytes do not match; original kept')
        result[off:off + len(before)] = after
    if digest(result) != plan['patched_sha256']:
        raise ValueError('Patched hash mismatch; original kept')
    return bytes(result)


def atomic(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix='.' + path.name + '.formats-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.fchmod(f.fileno(), mode)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def save_state(report):
    """Write the state file only when it would actually change."""
    try:
        prev = json.loads(STATE.read_text()) if STATE.exists() else {}
    except (OSError, ValueError):
        prev = {}
    if prev.get('sha256') == report.get('sha256') and \
            prev.get('status') == report.get('status'):
        return
    atomic(STATE, (json.dumps(report, indent=2) + '\n').encode(), 0o600)


def install():
    plan = json.loads(PLAN.read_text())
    data = TARGET.read_bytes()
    sha = digest(data)

    known = [plan['patched_sha256']] + list(plan.get('known_patched_sha256', []))
    if sha in known or verify_fixed(data, plan):
        report = {'status': 'already-fixed', 'sha256': sha,
                  'verified': 'all patch sites carry the fix bytes'}
        save_state(report)
        return report

    if sha != plan['original_sha256']:
        return {'status': 'unsupported-version',
                'detail': 'MainUI is not a known version and does not carry '
                          'the fixes; original kept',
                'sha256': sha}

    result = patched(data, plan)
    backup = UDISK / '.tg5050-setup/backups/MainUI.formats-original'
    if backup.exists() and digest(backup.read_bytes()) != plan['original_sha256']:
        raise RuntimeError('Existing menu backup differs; no changes made')
    mode = stat.S_IMODE(TARGET.stat().st_mode)
    if not backup.exists():
        atomic(backup, data, mode)
    if digest(backup.read_bytes()) != plan['original_sha256']:
        raise RuntimeError('Menu backup failed verification; original kept')
    atomic(TARGET, result, mode)
    report = {'status': 'installed', 'sha256': sha,
              'original_sha256': plan['original_sha256'],
              'patched_sha256': plan['patched_sha256'],
              'backup': str(backup)}
    atomic(STATE, (json.dumps(report, indent=2) + '\n').encode(), 0o600)
    return report


if __name__ == '__main__':
    print(json.dumps(install()))
