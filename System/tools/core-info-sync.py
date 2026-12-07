#!/usr/bin/python3
"""core-info-sync.py - fix stale RetroArch core .info files.

Updated cores (.so) often keep their old .info metadata, so RetroArch's
core list shows wrong versions/extensions. For every core whose .so is
newer than its .info (or whose .info is missing), the version,
display_name and supported_extensions lines are rewritten from the real
values the core reports (probe cache from EmuSettings; falls back to
strings inside the .so). Existing descriptions/licenses are preserved.
The RA core_info.cache is removed afterwards so RetroArch re-parses.
"""
import glob
import json
import os
import re
import subprocess
import sys

CORES = '/mnt/SDCARD/RetroArch/.retroarch/cores'
CACHE = '/mnt/SDCARD/Data/EmuSettings/cache/probe'
DRY = '--dry' in sys.argv


def core_meta(so_path):
    """name/version/extensions from the probe cache, else from .so strings."""
    cp = os.path.join(CACHE, os.path.basename(so_path) + '.json')
    if os.path.isfile(cp):
        try:
            d = json.load(open(cp))
            st = os.stat(so_path)
            if d.get('sig') == '%d:%d' % (st.st_size, int(st.st_mtime)):
                return d.get('name') or '', d.get('version') or '', d.get('extensions') or ''
        except Exception:
            pass
    try:
        out = subprocess.run(['strings', so_path], capture_output=True, timeout=60).stdout
        txt = out.decode('utf-8', 'replace')
        m = re.search(r'([A-Za-z0-9 .+()-]{2,40})\sv?(\d+\.\d+[\w.+-]*)\s', txt)
        if m:
            return m.group(1).strip(), m.group(2).strip(), ''
    except Exception:
        pass
    return '', '', ''


def update_info_key(lines, key, value):
    pat = re.compile(r'^%s\s*=' % re.escape(key), re.I)
    for i, l in enumerate(lines):
        if pat.match(l.strip()):
            lines[i] = '%s = "%s"' % (key, value)
            return lines
    lines.append('%s = "%s"' % (key, value))
    return lines


def main():
    changed = []
    for so in sorted(glob.glob(CORES + '/*_libretro.so')):
        info = so[:-3] + '.info'
        if os.path.isfile(info) and os.path.getmtime(info) >= os.path.getmtime(so):
            continue
        name, version, exts = core_meta(so)
        if not version and not os.path.isfile(info):
            continue  # nothing to write
        if os.path.isfile(info):
            try:
                lines = open(info).read().split('\n')
            except OSError:
                continue
        else:
            lines = ['display_name = ""', 'corename = "%s"' % os.path.basename(so)[:-12],
                     'description = "%s"' % (name or os.path.basename(so)[:-12]),
                     'supported_extensions = ""', 'authors = "libretro"', 'license = "?"',
                     'version = ""']
        if version:
            update_info_key(lines, 'version', version)
        if name:
            update_info_key(lines, 'corename', name)
            # display_name keeps a nice case ("FinalBurn Neo" not "fbneo")
            if not any(l.strip().lower().startswith('display_name') and len(l.split('"')) > 2 for l in lines):
                update_info_key(lines, 'display_name', name)
        if exts:
            update_info_key(lines, 'supported_extensions', exts.replace('|', '|'))
        text = '\n'.join(lines).rstrip('\n') + '\n'
        if not text.startswith('# '):
            text = '# synced by core-info-sync (System/tools)\n' + text
        changed.append((os.path.basename(info), version, os.path.isfile(info)))
        if not DRY:
            with open(info, 'w') as f:
                f.write(text)
    print('stale/missing info files: %d' % len(changed))
    for c in changed[:25]:
        print('  %-42s version=%-22s existed=%s' % c)
    if not DRY:
        for f in glob.glob(CORES + '/core_info.cache'):
            os.unlink(f)
        print('core_info.cache removed (RetroArch will re-parse)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
