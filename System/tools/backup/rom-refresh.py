#!/usr/bin/env python3
"""rom-refresh.py - one-shot ROM/menu synchronization for the stock TrimUI
TG5050 firmware. No daemon, no polling, no state files: every pass re-scans
the real tree and repairs whatever drifted since the last pass.

For every console declared in Emus/<SYS>/config.json (or config.json.off):

  1. New ROMs      - files matching the console's extlist (recursive; dot
                     folders, symlinks and map.txt-hidden entries skipped)
                     are appended to Roms/<SYS>/gamelist.xml, and map.txt
                     display-name aliases are created for them.
  2. Renames      - <game> entries whose file no longer exists are removed
     / deletions    from gamelist.xml together with their stale map.txt
                     aliases (no ghost of the old name is left behind).
  3. Hide/Show    - a console with no supported ROM file left is hidden
     consoles       (config.json -> config.json.off); a hidden console
                     that gained games is shown again.  Roms/map.txt (the
                     root folder list) and Roms/gamelist.xml are kept in
                     step with the same visibility state.
  4. Metadata     - <game> blocks written by Game Scraper (name, desc,
     changes        poster, rating, ...) are preserved untouched.  Whenever
                     the xml or the ROM tree is newer than a console's
                     <SYS>_cache*.db - or the db's game set no longer
                     matches the scan - the stale db is deleted; MainUI
                     rebuilds it from gamelist.xml (path, name, image)
                     the next time the console is opened, so scraped
                     posters/info become visible.
  5. Folders       - ROMs inside sub-folders show IN THE GAME MENU: the
     in the menu    scan is recursive, every folder that holds ROMs gets a
     (type=1, browsable) row in <SYS>_cache*.db and its games carry the
     folder as their parent path (ppath), exactly the convention the stock
     browser walks.  The cache is (re)written for consoles that have
     sub-folders; flat consoles keep the stock on-demand build.

Also drops dead game rows from Roms/recentlist.json.

Entry points (nothing else monitors the card - no watchers, no polling):
  System/starts/06-romsync.sh  boot: one deferred pass after the menu is
                               on screen (end of boot; boot time is not
                               affected).  Restarts MainUI once if anything
                               changed so it is visible immediately.
  Tools/refresh-roms.sh        manual / app entry point; Game Finder and
                               Game Scraper call it right after they apply
                               their changes.  When they run, MainUI is
                               not running (it relaunches when the app
                               exits), so a restart is usually not needed;
                               if MainUI IS running, it is restarted only
                               when something actually changed.

Flags: --dry (report only, change nothing), --no-restart, --boot
       (defer until the menu is up), --console NAME (one console only),
       --quiet, --sync-only (files only, for the stock Refresh Roms hook),
       --cache-only (rebuild folder cache rows only, rm hook stage 2).

Log: disabled (2026-11-27)
"""
import difflib
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time

SD = "/mnt/SDCARD"
EMUS = os.path.join(SD, "Emus")
ROMS = os.path.join(SD, "Roms")
RECENT = os.path.join(ROMS, "recentlist.json")
LOG = "/dev/null"
LOCK = "/tmp/rom-refresh.lock"
DBRX = re.compile(r".+_cache\d*\.db$", re.I)
TOL = 3.0          # mtime tolerance (FAT/exFAT 2 s timestamp granularity)
SQLITE = "sqlite3"

DRY = QUIET = NO_RESTART = BOOT = SYNC_ONLY = CACHE_ONLY = False
ONLY = None


def out(msg):
    if not QUIET:
        sys.stdout.write(msg + "\n")
        sys.stdout.flush()


def log(msg):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with open(LOG, "a") as f:
            f.write("%s %s\n" % (stamp, msg))
    except OSError:
        pass


def esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def unesc(text):
    return (str(text).replace("&lt;", "<").replace("&gt;", ">")
            .replace("&quot;", '"').replace("&apos;", "'")
            .replace("&amp;", "&"))


def clean_text(text):
    return " ".join(str(text).replace("\t", " ").replace("\r", " ")
                    .replace("\n", " ").split())


def display_name(path):
    """Scrub '(U)'/'(USA)'/'[!]' noise off a rom filename."""
    base = os.path.basename(path)
    stem = os.path.splitext(base)[0]
    stem = re.sub(r"\s*\((?:USA|Europe|Japan|World|U|E|J|En(?:,[A-Za-z]{2})*"
                  r"|[A-Za-z]{2}(?:,[A-Za-z]{2})+)\)\s*", " ", stem,
                  flags=re.I)
    stem = re.sub(r"\s*\[(?:!|b\d*|a\d*|h[^\]]*)\]\s*", " ", stem)
    stem = clean_text(stem)
    return stem or os.path.splitext(base)[0]


def atomic_write(path, data, mode=0o644):
    if DRY:
        out("dry: would write %s (%d bytes)" % (path, len(data)))
        return
    fd, tmp = tempfile.mkstemp(prefix=".rom-refresh-",
                               dir=os.path.dirname(path))
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def read_text(path):
    try:
        with open(path, "r", errors="replace") as f:
            return f.read()
    except OSError:
        return None


# ---------------------------------------------------------------- map.txt

def load_map(folder):
    aliases = {}
    text = read_text(os.path.join(folder, "map.txt"))
    if text:
        for line in text.splitlines():
            if "\t" in line:
                key, value = line.split("\t", 1)
                if key:
                    aliases[key] = value
    return aliases


def save_map(folder, aliases):
    lines = [clean_text(k) + "\t" + clean_text(v) for k, v in
             sorted(aliases.items(), key=lambda x: x[0].casefold())]
    data = ("\n".join(lines) + "\n").encode("utf-8")
    current = read_text(os.path.join(folder, "map.txt"))
    if current is None or current.encode("utf-8", "replace") != data:
        atomic_write(os.path.join(folder, "map.txt"), data)


# ---------------------------------------------------------------- scanning

class ScanError(Exception):
    pass


def _walk_error(err):
    raise ScanError(str(err))


def sd_ok():
    """The card is mounted and its Roms/Emus folders are listable."""
    try:
        if not os.path.ismount("/mnt/sdcard/mmcblk1p1"):
            return False
        return os.path.isdir(os.path.join(os.path.dirname(ROMS), "Emus")) and len(os.listdir(ROMS)) > 5
    except OSError:
        return False


def scan_roms(root, exts, want_mtimes=False):
    """All supported rom files under root (recursive) as
    [(relative path, absolute path, display name)], newest_mtime (unused, 0).
    Dot files/folders, symlinks and entries (files AND folders) marked
    '.hidden' in the map.txt of the folder that holds them are skipped.
    Raises ScanError if a folder cannot be read (the caller then leaves that
    console alone)."""
    roms = []

    def walk(folder, prefix):
        try:
            entries = list(os.scandir(folder))
        except OSError as err:
            raise ScanError(str(err))
        aliases = load_map(folder)
        files, dirs = [], []
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                if e.is_symlink():
                    continue
                (dirs if e.is_dir(follow_symlinks=False) else files).append(e.name)
            except OSError:
                continue
        for n in sorted(files):
            if aliases.get(n) == ".hidden":
                continue
            if os.path.splitext(n)[1].lower().lstrip(".") not in exts:
                continue
            full = folder + "/" + n
            roms.append((prefix + n, full, aliases.get(n) or display_name(full)))
        for d in sorted(dirs):
            if aliases.get(d) == ".hidden":      # folder hidden in the menu
                continue
            walk(folder + "/" + d, prefix + d + "/")

    walk(root, "")
    return roms, 0.0


# ---------------------------------------------------------------- consoles

def load_consoles():
    """Every Emus/<SYS> folder that has config.json or config.json.off."""
    consoles = []
    if not os.path.isdir(EMUS):
        return consoles
    for name in sorted(os.listdir(EMUS)):
        if name.startswith("_"):
            continue
        folder = os.path.join(EMUS, name)
        if not os.path.isdir(folder):
            continue
        cfg = os.path.join(folder, "config.json")
        state = "on"
        if not os.path.isfile(cfg):
            cfg = os.path.join(folder, "config.json.off")
            state = "off"
            if not os.path.isfile(cfg):
                continue
        try:
            with open(cfg, "r", errors="replace") as f:
                conf = json.load(f)
        except Exception:
            continue
        rompath = conf.get("rompath") or ""
        exts = {e.lower() for e in (conf.get("extlist") or "").split("|")
                if e}
        root = os.path.normpath(os.path.join(folder, rompath))
        if not rompath or not exts or \
                any(c["root"] == root for c in consoles):
            continue
        gl = conf.get("gamelist") or ""
        imgp = conf.get("imgpath") or ""
        img = os.path.normpath(os.path.join(folder, imgp)) if imgp else ""
        xml = os.path.normpath(os.path.join(folder, gl)) if gl else \
            os.path.join(root, "gamelist.xml")
        consoles.append({"sys": name, "cfg": cfg, "state": state,
                         "root": root, "exts": exts, "xml": xml, "img": img,
                         "rp": rompath.rstrip("/")})
    return consoles


def set_visible(con, visible):
    """Show/hide a console by (re)naming its Emus config file."""
    base = os.path.dirname(con["cfg"])
    on = os.path.join(base, "config.json")
    off = os.path.join(base, "config.json.off")
    if DRY:
        out("dry: would %s %s" % ("SHOW" if visible else "HIDE",
                                  con["sys"]))
        return
    if visible:
        if os.path.isfile(off) and not os.path.isfile(on):
            os.replace(off, on)
            out("SHOW %s" % con["sys"])
    else:
        if os.path.isfile(on):
            os.replace(on, off)
            out("HIDE %s" % con["sys"])


# ---------------------------------------------------------------- gamelist

BLOCK_RX = re.compile(r"[ \t]*<game>.*?</game>[ \t]*\n?", re.S)
IMG_EXT = (".png", ".jpg", ".jpeg")


def norm_rel(val):
    val = unesc(val.strip())
    return os.path.normpath(val) if val else ""


def tag_text(block, tag):
    m = re.search(r"<%s>(.*?)</%s>" % (tag, tag), block, re.S)
    return unesc(m.group(1).strip()) if m else ""


def put_tag(block, tag, value):
    ev = esc(value)
    rx = re.compile(r"<%s>.*?</%s>|<%s\s*/>" % (tag, tag, tag), re.S)
    if rx.search(block):
        return rx.sub(lambda m: "<%s>%s</%s>" % (tag, ev, tag), block, count=1)
    i = block.rfind("</game>")
    return block[:i].rstrip() + "\n    <%s>%s</%s>\n  " % (tag, ev, tag) + block[i:]


def art_find(con, rel, kind):
    """Poster/screenshot file that belongs to a rom, or None."""
    stem = os.path.splitext(rel)[0]
    root = con["root"]
    dirs = ([root + "/.media/covers", con["img"], root + "/.media/boxart"]
            if kind == "image" else [root + "/.media/screenshots", con["img"]])
    for d in dirs:
        for ext in IMG_EXT:
            p = d + "/" + stem + ext
            if d and os.path.isfile(p):
                return p
    return None


def art_ref(con, path):
    root = con["root"]
    return "./" + path[len(root) + 1:] if path.startswith(root + "/") \
        else os.path.relpath(path, root)


def link_art(con, rel, block):
    """A poster/screenshot file now exists but <image>/<thumbnail> is missing
    or points at nothing: point it at the file (metadata display)."""
    for tag, kind in (("image", "image"), ("thumbnail", "thumb")):
        cur = tag_text(block, tag)
        if cur:
            full = cur if cur.startswith("/") else os.path.join(con["root"], cur)
            if os.path.isfile(os.path.normpath(full)):
                continue
        cand = art_find(con, rel, kind)
        if cand:
            block = put_tag(block, tag, art_ref(con, cand))
    return block


def norm_stem(rel):
    stem = os.path.splitext(os.path.basename(rel))[0].lower()
    return re.sub(r"[^a-z0-9]+", " ", stem).strip()


def pair_renames(old_rels, new_rels):
    """{old: new} for files that were renamed/moved: same extension and a
    close name; each file used once, best matches first."""
    scored = []
    if len(old_rels) * len(new_rels) > 40000:
        return {}
    for o in old_rels:
        a, ext = norm_stem(o), os.path.splitext(o)[1].lower()
        for n in new_rels:
            if os.path.splitext(n)[1].lower() != ext:
                continue
            sm = difflib.SequenceMatcher(None, a, norm_stem(n))
            if sm.real_quick_ratio() < 0.75 or sm.quick_ratio() < 0.75:
                continue
            r = sm.ratio()
            if r >= 0.75:
                scored.append((r, o, n))
    scored.sort(reverse=True)
    pairs, uo, un = {}, set(), set()
    for r, o, n in scored:
        if o not in uo and n not in un:
            pairs[o] = n
            uo.add(o)
            un.add(n)
    return pairs


def sync_gamelist(con, roms, renamed):
    """New roms -> new <game>; vanished roms -> entry removed; renamed roms ->
    the old entry (with its scraped metadata) follows the file; posters that
    now exist are linked. Everything else in the xml is left untouched."""
    xml = con["xml"]
    text = read_text(xml)
    rels = {rel for rel, _, _ in roms}
    names = {rel: name for rel, _, name in roms}
    if not text or "<gameList" not in text or "</gameList>" not in text:
        fresh = ["  <game>\n    <path>./%s</path>\n    <name>%s</name>\n"
                 "  </game>\n" % (esc(rel), esc(name)) for rel, _, name in roms]
        if rels:
            body = ('<?xml version="1.0"?>\n<gameList>\n' + "".join(fresh) +
                    "</gameList>\n")
            atomic_write(xml, body.encode("utf-8"))
            out("%s: gamelist rebuilt with %d game(s)" % (con["sys"], len(fresh)))
            return True
        return False
    covered, gone = set(), []
    for m in BLOCK_RX.finditer(text):
        pm = re.search(r"<path>(.*?)</path>", m.group(0), re.S)
        if not pm:
            continue
        val = norm_rel(pm.group(1))
        if val in rels:
            covered.add(val)
        elif not os.path.lexists(os.path.join(con["root"], val)):
            gone.append(val)
    new_files = sorted(r for r in rels if r not in covered)
    pairs = pair_renames(gone, new_files) if gone and new_files else {}
    renamed.update(pairs)
    stats = {"removed": 0, "art": 0, "renamed": len(pairs)}
    seen = set()
    orphan = set()

    def fix(m):
        b = m.group(0)
        pm = re.search(r"<path>(.*?)</path>", b, re.S)
        if not pm:
            return b
        val = norm_rel(pm.group(1))
        if val in pairs:                       # renamed: keep the metadata
            new = pairs[val]
            old_auto = {display_name(val), os.path.splitext(os.path.basename(val))[0]}
            b = put_tag(b, "path", "./" + new)
            if tag_text(b, "name") in old_auto or not tag_text(b, "name"):
                b = put_tag(b, "name", names[new])
            val = new
        elif val not in rels or val in seen:
            stats["removed"] += 1
            if val not in rels and not os.path.lexists(os.path.join(con["root"], val)):
                for tag in ("image", "thumbnail", "marquee", "video"):
                    v = tag_text(b, tag)
                    if v:
                        orphan.add(os.path.normpath(v if v.startswith("/") else os.path.join(con["root"], v)))
            return ""
        seen.add(val)
        nb = link_art(con, val, b)
        if nb != b:
            stats["art"] += 1
        return nb

    body = BLOCK_RX.sub(fix, text)
    covered |= set(pairs.values())
    if orphan:                      # posters of games whose file is really gone
        still = set()
        for mm in BLOCK_RX.finditer(body):
            for tag in ("image", "thumbnail", "marquee", "video"):
                v = tag_text(mm.group(0), tag)
                if v:
                    still.add(os.path.normpath(v if v.startswith("/") else os.path.join(con["root"], v)))
        ok = [con["root"] + "/.media/", (con["img"] + "/") if con["img"] else "\0"]
        for f in orphan - still:
            if any(f.startswith(a) for a in ok) and os.path.isfile(f) and not DRY:
                try:
                    os.unlink(f)
                except OSError:
                    pass
    add = []
    for rel in new_files:
        if rel in covered:
            continue
        blk = "  <game>\n    <path>./%s</path>\n    <name>%s</name>\n" % (esc(rel), esc(names[rel]))
        img, th = art_find(con, rel, "image"), art_find(con, rel, "thumb")
        if img:
            blk += "    <image>%s</image>\n" % esc(art_ref(con, img))
        if th:
            blk += "    <thumbnail>%s</thumbnail>\n" % esc(art_ref(con, th))
        add.append(blk + "  </game>\n")
    if add:
        i = body.find("</gameList>")
        body = body[:i] + "".join(add) + body[i:]
    if body != text:
        atomic_write(xml, body.encode("utf-8"))
        out("%s: gamelist +%d/-%d, %d renamed, %d poster link(s)" % (
            con["sys"], len(add), stats["removed"], stats["renamed"], stats["art"]))
        return True
    return False


# ---------------------------------------------------------------- map sync

def sync_maps(con, roms, renamed):
    """Keep the map.txt of every folder that holds roms up to date."""
    changed = False
    byfolder = {}
    for rel, full, _ in roms:
        byfolder.setdefault(os.path.dirname(full), []).append(full)
    carried = {}
    for old, new in renamed.items():
        alias = load_map(os.path.dirname(os.path.join(con['root'], old))).get(os.path.basename(old))
        if alias and alias != '.hidden':
            carried[os.path.basename(new)] = alias
    for folder, files in byfolder.items():
        aliases = load_map(folder)
        before = dict(aliases)
        try:
            present = set(os.listdir(folder))
        except OSError:
            continue
        # drop stale aliases of files that are gone (renames/deletions),
        # but keep '.hidden' ones (the user hid those on purpose).
        for key in list(aliases):
            if key in ("map.txt", "gamelist.xml"):
                continue
            if aliases[key] != ".hidden" and key not in present:
                del aliases[key]
        for full in files:
            base = os.path.basename(full)
            if base not in aliases:
                aliases[base] = carried.get(base) or display_name(base)
        # metadata files/folders must never show up as games
        for marker in ("map.txt", "gamelist.xml", ".media", ".images",
                       ".disks", ".games"):
            if marker in present and aliases.get(marker) != ".hidden":
                aliases[marker] = ".hidden"
        if aliases != before:
            if DRY:
                out("dry: %s: %s/map.txt would change"
                    % (con["sys"], os.path.basename(folder)))
            else:
                save_map(folder, aliases)
            changed = True
    if changed and not DRY:
        out("%s: map.txt updated" % con["sys"])
    return changed


# ---------------------------------------------------------------- caches

def sql(db, query, readonly=True):
    cmd = [SQLITE, "-separator", "\t"]
    if readonly:
        cmd.append("-readonly")
    cmd.append(db)
    p = subprocess.run(cmd, input=(query + "\n").encode(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=20)
    if p.returncode:
        raise RuntimeError(p.stderr.decode("utf-8", "replace").strip()[:120])
    return p.stdout.decode("utf-8", "replace")


def db_game_set(db, con):
    """type=0 game paths of a cache db, normalized; empty set when the db
    has no recognized rom table (nothing to compare against)."""
    tables = sql(db, "SELECT name FROM sqlite_master WHERE type='table';"
                 ).splitlines()
    stem = DBRX.sub("", os.path.basename(db)) or con["sys"]
    table = None
    if stem + "_roms" in tables:
        table = stem + "_roms"
    else:
        for t in tables:
            if t.endswith("_roms"):
                table = t
                break
    if not table:
        return set()
    paths = sql(db, 'SELECT path FROM "%s" WHERE type=0;' % table).splitlines()
    return {os.path.normpath(p) for p in paths if p}


def clear_stale_caches(con, roms, newest, xml_changed):
    """Delete cache dbs that no longer reflect the xml / the rom tree.
    MainUI rebuilds a deleted cache from gamelist.xml the next time the
    console is opened, so deletion is always safe and self-healing."""
    removed = 0
    try:
        dbs = [os.path.join(con["root"], f) for f in
               os.listdir(con["root"]) if DBRX.fullmatch(f)]
    except OSError:
        return 0
    scan_set = {os.path.normpath(full) for _, full, _ in roms}
    for db in dbs:
        reason = None
        try:
            if os.path.getsize(db) == 0:
                reason = "empty"
            elif not xml_changed:
                db_mtime = os.path.getmtime(db)
                xml_mtime = os.path.getmtime(con["xml"]) \
                    if os.path.isfile(con["xml"]) else 0
                if xml_mtime > db_mtime + TOL:
                    reason = "metadata newer than cache"
                elif db_game_set(db, con) != scan_set:
                    reason = "cache game set out of step"
            if xml_changed and not reason:
                reason = "game set changed"
        except RuntimeError as exc:
            reason = reason or str(exc)
        except Exception as exc:
            reason = "unreadable (%s)" % type(exc).__name__
        if reason:
            if DRY:
                out("dry: %s: would delete %s (%s)"
                    % (con["sys"], os.path.basename(db), reason))
            else:
                try:
                    os.unlink(db)
                    removed += 1
                    out("%s: cache %s removed (%s)"
                        % (con["sys"], os.path.basename(db), reason))
                except OSError:
                    pass
    return removed


# ------------------------------------------------------- cache dbs (folders)

CACHE_COLS = ("id", "disp", "path", "imgpath", "type", "ppath",
              "pinyin", "cpinyin", "opinyin")


def stock_path(con, rel):
    """A path in the exact format MainUI itself stores:
    /mnt/SDCARD/Emus/<SYS>/<rompath>/./<rel>."""
    return "/mnt/SDCARD/Emus/%s/%s/./%s" % (con["sys"], con["rp"], rel)


def rel_of(con, full):
    """Path under the console's rom root as '/Sub/file.ext' (or file)."""
    return full[len(con["root"]) + 1:] if full.startswith(con["root"] + "/") \
        else os.path.basename(full)


def img_for(con, stem):
    """Poster file for a rom/folder stem (no extension), or None."""
    root = con["root"]
    cands = [root + "/.media/covers/" + stem + ".png",
             root + "/.media/boxart/" + stem + ".png"]
    if con["img"]:
        cands.append(con["img"] + "/" + stem + ".png")
    for p in cands:
        if os.path.isfile(p):
            return p
    return None


def cache_rows(con, roms):
    """Every row the console's cache db should hold: one type=0 row per rom
    and one type=1 row per folder that (indirectly) contains roms.  Games at
    the top level keep the stock ppath='.'; games inside a folder get the
    folder's own stock path as ppath, so the browser can walk into it."""
    folders = {}
    for rel, _, _ in roms:
        d = os.path.dirname(rel)
        while d:
            folders.setdefault(d, None)
            d = os.path.dirname(d)
    for d in list(folders):
        parent, base = os.path.split(d)
        alias = load_map(os.path.join(con["root"], parent)).get(base)
        folders[d] = alias if alias and alias != ".hidden" else base
    rows = []
    for d, disp in sorted(folders.items()):
        img = img_for(con, os.path.splitext(d)[0])
        rows.append({"type": 1, "disp": disp,
                     "path": stock_path(con, d),
                     "ppath": stock_path(con, os.path.dirname(d))
                     if os.path.dirname(d) else ".",
                     "imgpath": stock_path(con, rel_of(con, img))
                     if img else ""})
    for rel, full, name in sorted(roms):
        img = img_for(con, os.path.splitext(rel)[0])
        rows.append({"type": 0, "disp": name,
                     "path": stock_path(con, rel),
                     "ppath": stock_path(con, os.path.dirname(rel))
                     if os.path.dirname(rel) else ".",
                     "imgpath": stock_path(con, rel_of(con, img))
                     if img else ""})
    return rows


def _q(value):
    return "'" + str(value).replace("'", "''") + "'"


def sync_cache(con, roms):
    """Keep the console's <SYS>_cache*.db in step with the real tree,
    folder rows included - MainUI's own build lists folders only when its
    cache already carries type=1 rows with a ppath the browser can walk.
    Consoles without sub-folders are left to the stock on-demand build.
    Returns True only when the game/folder SET changed (worth a restart);
    cosmetic fixes (names, posters) are applied silently."""
    if DRY:
        return False
    sub = any(os.path.dirname(rel) for rel, _, _ in roms)
    try:
        dbs = [os.path.join(con["root"], f) for f in
               os.listdir(con["root"]) if DBRX.fullmatch(f)]
    except OSError:
        dbs = []
    if not sub:
        return False                    # flat console: stock behaviour
    want = cache_rows(con, roms)
    want_keys = [r["path"] for r in want]
    want_shape = {r["path"]: (r["type"], r["ppath"]) for r in want}
    structural = False
    changed = False
    if not dbs:
        dbs = [os.path.join(con["root"], con["sys"] + "_cache7.db")]
        fresh = True
    else:
        fresh = False
    for db in dbs:
        try:
            if not os.path.exists(db):
                fresh = True           # not built yet (or just deleted)
            elif os.path.getsize(db) == 0:
                fresh = True           # placeholder MainUI opened but never built
            elif not fresh:
                tables = sql(db, "SELECT name FROM sqlite_master WHERE "
                                 "type='table';").split()
                if not tables:
                    fresh = True
        except (OSError, RuntimeError):
            return False
        stem = DBRX.sub("", os.path.basename(db)) or con["sys"]
        table = stem + "_roms"
        if not re.fullmatch(r"\w+", table):
            continue
        try:
            have = {}
            if not fresh:
                for line in sql(db, 'SELECT id,disp,path,imgpath,type,ppath FROM '
                                    '"%s";' % table).splitlines():
                    parts = line.split("\t")
                    if len(parts) != 6:
                        continue
                    rid, disp, path, imgpath, typ, ppath = parts
                    have[path] = (rid, disp, imgpath, typ, ppath)
                have_shape = {p: (int(t), pp) for p, (_r, _d, _i, t, pp)
                              in have.items()}
                if have_shape == want_shape and all(
                        have[p][1] == next(r["disp"] for r in want
                                           if r["path"] == p)
                        for p in want_keys if p in have):
                    continue            # already correct: no write, no churn
                if have_shape != want_shape:
                    structural = True
            statements = []
            if fresh:
                structural = True
                statements.append('CREATE TABLE %s (id INTEGER PRIMARY KEY '
                                  'AUTOINCREMENT,disp TEXT NOT NULL,path TEXT '
                                  'NOT NULL,imgpath TEXT NOT NULL,type INTEGER '
                                  'DEFAULT 0,ppath TEXT NOT NULL,pinyin TEXT '
                                  'NOT NULL,cpinyin TEXT NOT NULL,opinyin TEXT '
                                  'NOT NULL);' % table)
                for r in sorted(want, key=lambda r: (r["type"] != 1,
                                                     r["disp"].casefold())):
                    statements.append(
                        'INSERT INTO %s (disp,path,imgpath,type,ppath,pinyin,'
                        'cpinyin,opinyin) VALUES(%s,%s,%s,%d,%s,%s,%s,%s);'
                        % (table, _q(r["disp"]), _q(r["path"]), _q(r["imgpath"]),
                           r["type"], _q(r["ppath"]), _q(r["disp"]),
                           _q(r["disp"]), _q(r["disp"])))
            else:
                keep = set(want_keys)
                want_by_path = {r["path"]: r for r in want}
                for r in want:
                    cur = have.get(r["path"])
                    if cur is None:
                        statements.append(
                            'INSERT INTO %s (disp,path,imgpath,type,ppath,pinyin,'
                            'cpinyin,opinyin) VALUES(%s,%s,%s,%d,%s,%s,%s,%s);'
                            % (table, _q(r["disp"]), _q(r["path"]), _q(r["imgpath"]),
                               r["type"], _q(r["ppath"]), _q(r["disp"]),
                               _q(r["disp"]), _q(r["disp"])))
                    elif cur[1:] != (r["disp"], r["imgpath"], str(r["type"]),
                                     r["ppath"]):
                        statements.append(
                            'UPDATE %s SET disp=%s,imgpath=%s,type=%d,ppath=%s,'
                            'pinyin=%s,cpinyin=%s,opinyin=%s WHERE id=%s;'
                            % (table, _q(r["disp"]), _q(r["imgpath"]), r["type"],
                               _q(r["ppath"]), _q(r["disp"]), _q(r["disp"]),
                               _q(r["disp"]), cur[0]))
                for path, (rid, *_rest) in have.items():
                    if path not in keep:
                        statements.append('DELETE FROM %s WHERE id=%s;'
                                          % (table, rid))
            if not statements:
                continue
            fd, tmp = tempfile.mkstemp(prefix=".cache-refresh-",
                                       dir=os.path.dirname(db))
            os.close(fd)
            os.unlink(tmp)
            try:
                if not fresh:
                    sql(db, ".backup '%s'" % tmp.replace("'", "''"), readonly=False)
                sql(tmp, "BEGIN;" + "".join(statements) + "COMMIT;",
                    readonly=False)
                if sql(tmp, "PRAGMA integrity_check;").strip() != "ok":
                    raise RuntimeError("integrity check failed")
                os.chmod(tmp, 0o644)
                os.replace(tmp, db)
                changed = True
                out("%s: cache %s now lists %d game(s) in %d folder(s)"
                    % (con["sys"], os.path.basename(db),
                       sum(1 for r in want if r["type"] == 0),
                       sum(1 for r in want if r["type"] == 1)))
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        except RuntimeError as exc:
            out("%s: cache sync failed (%s)" % (con["sys"], exc))
    return changed and structural


# ---------------------------------------------------------------- root list

def sync_root(visible_map):
    """Keep Roms/map.txt + Roms/gamelist.xml in step with visibility."""
    aliases = load_map(ROMS)
    new = {}
    for child in sorted(os.listdir(ROMS)):
        if child in visible_map:
            new[child] = child if visible_map[child] else ".hidden"
        else:
            new[child] = aliases.get(child, ".hidden")
    if new != aliases:
        if DRY:
            out("dry: Roms/map.txt would change")
        else:
            save_map(ROMS, new)
            out("Roms: map.txt updated")
    text = read_text(os.path.join(ROMS, "gamelist.xml"))
    decl = '<?xml version="1.0"?>'
    if text and text.startswith("<?xml"):
        decl = text.split("\n", 1)[0]
    entries = "".join(
        "  <folder>\n    <path>./%s</path>\n    <name>%s</name>\n"
        "  </folder>\n" % (esc(name), esc(name))
        for name in sorted(n for n, v in visible_map.items() if v))
    body = decl + "\n<gameList>\n" + entries + "</gameList>\n"
    if body != text:
        if DRY:
            out("dry: Roms/gamelist.xml would change")
        else:
            atomic_write(os.path.join(ROMS, "gamelist.xml"),
                         body.encode("utf-8"))
            out("Roms: gamelist.xml updated")


# ---------------------------------------------------------------- recent / favourites

FAV = os.path.join(ROMS, "favourite2.json")


def fix_user_lists(ren):
    """Recent + favourites follow renamed roms; dead recent rows are dropped."""
    total = 0
    for path in (RECENT, FAV):
        text = read_text(path)
        if text is None:
            continue
        lines, changed = [], False
        for line in text.split("\n"):
            if line.strip():
                try:
                    obj = json.loads(line)
                    rp = obj.get("rompath") or ""
                    if rp in ren:
                        obj["rompath"] = ren[rp]
                        line = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
                        changed = True
                        total += 1
                    elif path == RECENT and str(obj.get("type")) == "23" \
                            and rp.startswith("/mnt/") and not os.path.exists(rp):
                        changed = True
                        total += 1
                        continue
                except Exception:
                    pass
            lines.append(line)
        if changed:
            if DRY:
                out("dry: %s would change" % os.path.basename(path))
            else:
                mode = stat.S_IMODE(os.stat(path).st_mode)
                atomic_write(path, "\n".join(lines).encode("utf-8"), mode)
                out("%s: %d row(s) updated" % (os.path.basename(path), total))
    return total


# ---------------------------------------------------------------- mainui

def mainui_pid():
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/comm" % pid) as f:
                if f.read().strip() == "MainUI":
                    return int(pid)
        except OSError:
            continue
    return None


def restart_mainui():
    pid = mainui_pid()
    if pid is None:
        return False
    if os.path.exists('/tmp/cmd_to_run.sh') or os.path.exists('/tmp/.cmdenc'):
        return False
    try:
        os.kill(pid, 9)
        out("MainUI restarted (changes are now visible)")
        return True
    except OSError:
        return False


def wait_for_menu(timeout=60.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if mainui_pid() is not None:
            time.sleep(1.5)     # let the first menu draw settle
            return True
        time.sleep(0.25)
    return False


# ---------------------------------------------------------------- main

FPFILE = "/mnt/UDISK/.rom-refresh-fp.json"


def _st(path):
    try:
        st = os.stat(path)
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return None


def fingerprint(con, roms):
    """What a console's gamelist/map sync depends on; same value = nothing to do."""
    h = hashlib.md5()
    for rel, _, name in roms:
        h.update(("%s\0%s\n" % (rel, name)).encode("utf-8", "surrogateescape"))
    root = con["root"]
    parts = [h.hexdigest(), con["state"], _st(con["xml"]), _st(root + "/map.txt")]
    for d in (root + "/.media/covers", root + "/.media/boxart",
              root + "/.media/screenshots", con["img"]):
        parts.append(_st(d) if d else None)
    return json.dumps(parts)


def load_fps():
    try:
        return json.loads(read_text(FPFILE) or "{}")
    except ValueError:
        return {}


def refresh():
    if not sd_ok():
        out("card not ready; nothing changed")
        return 0
    if CACHE_ONLY:
        # rm-hook second stage: a cache db was just deleted by the stock
        # Refresh Roms action; rebuild every folder-carrying cache so the
        # stock rebuild does not flatten the folder structure away.
        changed = 0
        for con in load_consoles():
            if not os.path.isdir(con["root"]):
                continue
            if ONLY and con["sys"].upper() != ONLY.upper():
                continue
            try:
                roms, _newest = scan_roms(con["root"], con["exts"],
                                          want_mtimes=False)
            except (ScanError, OSError):
                continue
            if roms and sync_cache(con, roms):
                changed += 1
        out("cache pass done: %d cache db(s) rebuilt" % changed)
        return changed
    pending = []
    fps, fps_dirty = load_fps(), False
    consoles = load_consoles()
    changed = 0
    visible_map = {}
    ren_paths = {}
    shown = hidden = 0
    for con in consoles:
        # root-list entries are keyed by the ROM FOLDER name (e.g. PPSSPP
        # console lives in Roms/PSP, WSC in Roms/WS - folder name wins).
        folder_name = os.path.basename(con["root"])
        in_root_list = os.path.dirname(con["root"]) == ROMS
        if not os.path.isdir(con["root"]):
            if in_root_list:
                visible_map[folder_name] = False
            if con["state"] == "on":
                pending.append((con, folder_name, in_root_list))
                if in_root_list:
                    visible_map[folder_name] = True
            continue
        # mtime sweep only pays off when there are caches to freshness-check
        try:
            has_cache = any(DBRX.fullmatch(f) for f in
                            os.listdir(con["root"]))
        except OSError:
            has_cache = False
        try:
            roms, newest = scan_roms(con["root"], con["exts"],
                                    want_mtimes=False)
        except (ScanError, OSError) as exc:
            out("%s: scan failed (%s); left as is" % (con["sys"], exc))
            if in_root_list:
                visible_map[folder_name] = con["state"] == "on"
            continue
        has_games = bool(roms)
        if in_root_list:
            visible_map[folder_name] = has_games or con["state"] == "on"
        if not has_games and con["state"] == "on":
            pending.append((con, folder_name, in_root_list))
        elif has_games and con["state"] != "on":
            set_visible(con, True)
            changed += 1
            shown += 1
        if not has_games:
            continue
        if ONLY and con["sys"].upper() != ONLY.upper():
            continue
        try:
            renamed = {}
            fp = fingerprint(con, roms)
            if fps.get(con["sys"]) == fp and not DRY:
                xml_changed = map_changed = False          # nothing changed since last sync
            else:
                xml_changed = sync_gamelist(con, roms, renamed)
                map_changed = sync_maps(con, roms, renamed)
                if not DRY:
                    fps[con["sys"]] = fingerprint(con, roms)
                    fps_dirty = True
            dropped = 0 if SYNC_ONLY else clear_stale_caches(con, roms, newest, xml_changed or map_changed)
            # folder rows + parent paths in the game-list caches: without
            # them MainUI shows no folder contents even though gamelist.xml
            # and map.txt already know about every rom under a sub-folder.
            if sync_cache(con, roms):
                changed += 1
            for old, new in renamed.items():
                pre = '/mnt/SDCARD/Emus/%s/%s/./' % (con['sys'], con['rp'])
                ren_paths[pre + old] = pre + new
            if xml_changed or map_changed or dropped:
                changed += 1
        except Exception as exc:
            out("%s: error (%s)" % (con["sys"], exc))
    if fps_dirty:
        try:
            atomic_write(FPFILE, json.dumps(fps).encode("utf-8"), 0o600)
        except OSError:
            pass
    if pending:
        if len(pending) > 10:
            out("refusing to hide %d consoles at once (card problem?); nothing hidden" % len(pending))
        else:
            time.sleep(3)     # second look: the card must still be fine and still empty
            for con, folder_name, in_root_list in pending:
                if not sd_ok():
                    out("card went away; nothing hidden")
                    break
                try:
                    again, _ = scan_roms(con["root"], con["exts"], want_mtimes=False) if os.path.isdir(con["root"]) else ([], 0)
                except (ScanError, OSError):
                    continue
                if again:
                    continue
                set_visible(con, False)
                changed += 1
                hidden += 1
                if in_root_list:
                    visible_map[folder_name] = False
    if not ONLY:
        try:
            sync_root(visible_map)
        except Exception as exc:
            out("root list: error (%s)" % exc)
        try:
            if fix_user_lists(ren_paths):
                changed += 1
        except Exception as exc:
            out("recentlist: error (%s)" % exc)
    out("pass done: %d console(s) with games, shown %d, hidden %d"
        % (sum(1 for v in visible_map.values() if v), shown, hidden))
    return changed


def main():
    global DRY, QUIET, NO_RESTART, BOOT, ONLY, SYNC_ONLY, CACHE_ONLY
    args = sys.argv[1:]
    for i, arg in enumerate(args):
        if arg == "--dry":
            DRY = True
        elif arg == "--quiet":
            QUIET = True
        elif arg == "--no-restart":
            NO_RESTART = True
        elif arg == "--sync-only":     # menu Refresh Roms: files only, MainUI rebuilds its own cache
            SYNC_ONLY = NO_RESTART = True
        elif arg == "--cache-only":    # rm hook stage 2: rebuild folder cache rows
            CACHE_ONLY = NO_RESTART = True
        elif arg == "--boot":
            BOOT = True
        elif arg == "--console" and i + 1 < len(args):
            ONLY = args[i + 1]
    try:
        lock = open(LOCK, "w")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        out("another refresh is already running; nothing to do")
        return 0
    try:
        if BOOT and not DRY:
            try:
                os.nice(5)
            except OSError:
                pass
            try:
                open(LOG, "w").close()      # fresh log each boot
            except OSError:
                pass
            out("waiting for the menu (end of boot)...")
            wait_for_menu()
            for _ in range(60):          # card must be mounted and listable
                if sd_ok():
                    break
                time.sleep(1)
            time.sleep(2)
        t0 = time.monotonic()
        changed = refresh()
        out("finished in %.1fs, %d change group(s)"
            % (time.monotonic() - t0, changed))
        log("pass: changed=%d" % changed)
        if changed and not DRY and not NO_RESTART:
            restart_mainui()
        return 0
    finally:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
