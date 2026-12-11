"""Small web UI for restoring itzg/mc-backup archives.

Restore flow:
  1. check the archive (tar -t) and the free disk space
  2. stop the containers (backup, tunnel, Minecraft)
  3. move data/ to data.alt-<timestamp>/
  4. extract the archive into data/ (automatic rollback on failure)
  5. start the containers again
"""
import base64
import hmac
import os
import re
import secrets
import shutil
import subprocess
import threading
import time

from flask import (Flask, abort, g, has_request_context, jsonify, redirect,
                   render_template_string, request, send_from_directory, session, url_for)

APP_VERSION = "1.2.0"
BUILD_SHA = (os.environ.get("BUILD_SHA") or "")[:7]
BUILD_DATE = os.environ.get("BUILD_DATE") or ""
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

MC_DIR = os.environ.get("MC_DIR", "/mc")
DATA = os.path.join(MC_DIR, "data")
BACKUPS = os.path.join(MC_DIR, "backups")
DOCKER = os.environ.get("DOCKER_BIN", "docker")
PASSWORD = os.environ.get("APP_PASSWORD", "")
STOP_ORDER = [c for c in os.environ.get(
    "STOP_ORDER", "minecraft-backup,playit,minecraft").split(",") if c]
START_ORDER = [c for c in os.environ.get(
    "START_ORDER", "minecraft,playit,minecraft-backup").split(",") if c]
BACKUP_CONTAINER = os.environ.get("BACKUP_CONTAINER", "minecraft-backup")
DATA_UID = int(os.environ.get("DATA_UID", "1000"))
DATA_GID = int(os.environ.get("DATA_GID", "1000"))
KEEP_OLD = int(os.environ.get("KEEP_OLD", "2"))
MC_STOP_TIMEOUT = os.environ.get("MC_STOP_TIMEOUT", "120")  # seconds the Minecraft container gets to save and stop
MC_CONTAINER = os.environ.get("MC_CONTAINER", "minecraft")  # container that gets MC_STOP_TIMEOUT
UI_LANG = os.environ.get("UI_LANG", "").lower()  # "de" or "en"; empty = follow the browser

NAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.tar\.gz$")
ALT_RE = re.compile(r"^data\.alt-\d{8}-\d{6}$")

if not PASSWORD:
    raise SystemExit("APP_PASSWORD is not set - please choose a password.")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict")

STATE_LOCK = threading.Lock()
STATE = {"lang": UI_LANG if UI_LANG in ("en", "de") else "en", "running": False, "kind": None, "name": None, "result": None, "log": [],
         "progress": None}
FAILS = {}  # ip -> [anzahl, erster_versuch, gesperrt_bis]


class JobError(Exception):
    pass


# ---------------------------------------------------------------- Language
LANGS = ("en", "de")
DE = {'Timed out': 'Zeitüberschreitung',
 '… (%d earlier lines omitted)': '… (%d frühere Zeilen ausgelassen)',
 'not found': 'nicht gefunden',
 'unknown': 'unbekannt',
 'Invalid file name.': 'Ungültiger Dateiname.',
 'Archive not found.': 'Archiv nicht gefunden.',
 'Archive is outside the backup folder.': 'Archiv liegt außerhalb des Backup-Ordners.',
 'Invalid folder name.': 'Ungültiger Ordnername.',
 'Previous state not found.': 'Zwischenstand nicht gefunden.',
 'Folder is outside the data directory.': 'Ordner liegt außerhalb des Datenverzeichnisses.',
 'Archive is corrupt or empty (tar -t fails). Nothing was changed.': 'Archiv ist beschädigt oder '
                                                                     'leer (tar -t schlägt fehl). '
                                                                     'Es wurde nichts verändert.',
 'WARNING: Neither server.properties nor level.dat found in the archive.': 'WARNUNG: Weder '
                                                                           'server.properties noch '
                                                                           'level.dat im Archiv '
                                                                           'gefunden.',
 'WARNING: chown failed, please check the permissions.': 'WARNUNG: chown fehlgeschlagen, Rechte '
                                                         'bitte prüfen.',
 'Container %s does not exist, skipped.': 'Container %s existiert nicht, übersprungen.',
 'Container %s could not be stopped. Nothing was changed.': 'Container %s ließ sich nicht stoppen. '
                                                            'Es wurde nichts verändert.',
 'WARNING: Container %s could not be started: %s': 'WARNUNG: Container %s ließ sich nicht starten: '
                                                   '%s',
 'Deleting oldest previous state %s': 'Lösche ältesten Zwischenstand %s',
 'Checking archive': 'Archiv prüfen',
 'Checking archive %s …': 'Prüfe Archiv %s …',
 'Archive OK (%d entries).': 'Archiv in Ordnung (%d Einträge).',
 'Not enough free space (%s free).': 'Zu wenig freier Platz (%s frei).',
 'Stopping %s': 'Stoppe %s',
 'Saving current state': 'Sichere aktuellen Stand',
 'Current state saved to %s': 'Aktueller Stand gesichert nach %s',
 'Extracting backup': 'Entpacke Backup',
 'Extraction failed.': 'Entpacken fehlgeschlagen.',
 'The data folder is empty after extraction.': 'Nach dem Entpacken ist der Datenordner leer.',
 'Extracted.': 'Entpackt.',
 'Rolling back to the previous state …': 'Rolle zurück auf den vorherigen Stand …',
 'Previous state restored.': 'Vorheriger Stand wiederhergestellt.',
 'Starting %s': 'Starte %s',
 'Done': 'Fertig',
 'Done. The server is starting now, this takes one to two minutes.': 'Fertig. Der Server startet '
                                                                     'jetzt, das dauert ein bis '
                                                                     'zwei Minuten.',
 'Backup running': 'Backup läuft',
 'Starting backup …': 'Starte Backup …',
 'Backup failed.': 'Backup fehlgeschlagen.',
 'Backup finished.': 'Backup abgeschlossen.',
 'Deleting %s': 'Lösche %s',
 'Deleting %s (%s) …': 'Lösche %s (%s) …',
 '%s could not be deleted completely.': '%s ließ sich nicht vollständig löschen.',
 'Done. %s freed.': 'Fertig. %s freigegeben.',
 'No previous states found.': 'Keine Zwischenstände vorhanden.',
 'ERROR: %s': 'FEHLER: %s',
 'Unexpected error: %r': 'Unerwarteter Fehler: %r',
 'Too many attempts. Please try again later.': 'Zu viele Versuche. Bitte später erneut probieren.',
 'Wrong password.': 'Falsches Passwort.',
 'Today': 'Heute',
 'Yesterday': 'Gestern',
 'Login required': 'Anmeldung erforderlich',
 'Password': 'Passwort',
 'Log in': 'Anmelden',
 'Restore & clean up your world': 'Welt zurückspielen & aufräumen',
 'Log out': 'Abmelden',
 'Working …': 'Vorgang läuft …',
 'Reload': 'Neu laden',
 'Back up now': 'Backup jetzt',
 'Create a backup now?': 'Jetzt ein Backup erstellen?',
 'latest': 'neuestes',
 'Stop the server and restore the state from %s?\n\nThe current state is kept as data.alt-…': 'Server '
                                                                                              'stoppen '
                                                                                              'und '
                                                                                              'Stand '
                                                                                              '%s '
                                                                                              'wiederherstellen?\n'
                                                                                              '\n'
                                                                                              'Der '
                                                                                              'aktuelle '
                                                                                              'Stand '
                                                                                              'wird '
                                                                                              'als '
                                                                                              'data.alt-… '
                                                                                              'gesichert.',
 'Restore': 'Wiederherstellen',
 'No archives found.': 'Keine Archive gefunden.',
 'Previous states': 'Zwischenstände',
 'Delete all': 'Alle löschen',
 'Permanently delete all %d previous states (%s)?\n\nThis cannot be undone.': 'Alle %d '
                                                                              'Zwischenstände (%s) '
                                                                              'endgültig löschen?\n'
                                                                              '\n'
                                                                              'Das kann nicht '
                                                                              'rückgängig gemacht '
                                                                              'werden.',
 'Before every restore the current state is kept here; the latest %d are retained automatically. Free space: %s.': 'Vor '
                                                                                                                   'jedem '
                                                                                                                   'Restore '
                                                                                                                   'wird '
                                                                                                                   'der '
                                                                                                                   'aktuelle '
                                                                                                                   'Stand '
                                                                                                                   'hier '
                                                                                                                   'abgelegt, '
                                                                                                                   'die '
                                                                                                                   'letzten '
                                                                                                                   '%d '
                                                                                                                   'bleiben '
                                                                                                                   'automatisch '
                                                                                                                   'erhalten. '
                                                                                                                   'Freier '
                                                                                                                   'Platz: '
                                                                                                                   '%s.',
 'Folder': 'Ordner',
 'Created': 'Erstellt',
 'Size': 'Größe',
 'Delete': 'Löschen',
 'Permanently delete %s (%s)?\n\nThis cannot be undone.': '%s (%s) endgültig löschen?\n'
                                                          '\n'
                                                          'Das kann nicht rückgängig gemacht '
                                                          'werden.',
 'none': 'keine',
 'Failed': 'Fehlgeschlagen'}


def cur_lang():
    """UI language: UI_LANG if set, else the browser's Accept-Language, else English.
    Background jobs use the language of the request that started them."""
    if has_request_context():
        if not getattr(g, "lang", None):
            g.lang = UI_LANG if UI_LANG in LANGS else (request.accept_languages.best_match(LANGS) or "en")
        return g.lang
    return STATE.get("lang", "en")


def _(msg):
    return DE.get(msg, msg) if cur_lang() == "de" else msg


def fmt_date(ts, with_time=True):
    if cur_lang() == "de":
        return time.strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y", ts)
    return time.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d", ts)


# ---------------------------------------------------------------- Helpers
def log(msg):
    with STATE_LOCK:
        STATE["log"].append("[%s] %s" % (time.strftime("%H:%M:%S"), msg))


def progress(done, total, label):
    """Progress shown as an XP bar in the UI."""
    with STATE_LOCK:
        STATE["progress"] = {"done": done, "total": total, "label": label}


def run(cmd, timeout=None):
    log("$ " + " ".join(cmd))
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        log(_("Timed out"))
        return 124, "timeout"
    except FileNotFoundError as e:
        return 127, str(e)
    out = (p.stdout + p.stderr).strip()
    if out:
        lines = out.splitlines()
        if len(lines) > 15:
            log(_("… (%d earlier lines omitted)") % (len(lines) - 15))
            lines = lines[-15:]
        for line in lines:
            log(line[:300])
    return p.returncode, out


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def list_backups():
    items = []
    try:
        with os.scandir(BACKUPS) as it:
            for e in it:
                if NAME_RE.match(e.name) and e.is_file(follow_symlinks=False):
                    st = e.stat()
                    items.append({"name": e.name, "size": st.st_size,
                                  "size_h": human(st.st_size), "mtime": st.st_mtime,
                                  "date": fmt_date(time.localtime(st.st_mtime))})
    except FileNotFoundError:
        pass
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


WEEKDAYS = {"de": ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"],
            "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]}
MC_VER_RE = re.compile(r"^world-(\d+(?:\.\d+)+)-\d{8}")


def group_backups(items):
    """Group backups (newest first) by day: Today, Yesterday, weekday + date."""
    today = time.strftime("%Y%m%d")
    yesterday = time.strftime("%Y%m%d", time.localtime(time.time() - 86400))
    groups = []
    for b in items:
        lt = time.localtime(b["mtime"])
        key = time.strftime("%Y%m%d", lt)
        if not groups or groups[-1]["key"] != key:
            if key == today:
                label = _("Today")
            elif key == yesterday:
                label = _("Yesterday")
            else:
                label = "%s %s" % (WEEKDAYS[cur_lang()][lt.tm_wday], fmt_date(lt, with_time=False))
            groups.append({"key": key, "label": label, "rows": []})
        m = MC_VER_RE.match(b["name"])
        b["time"] = time.strftime("%H:%M", lt)
        b["mc"] = m.group(1) if m else ""
        groups[-1]["rows"].append(b)
    for g in groups:
        g["count"] = len(g["rows"])
        g["size_h"] = human(sum(i["size"] for i in g["rows"]))
    return groups


def list_alts():
    """Previous states (data.alt-<timestamp>), newest first. Real folders only, no symlinks."""
    try:
        names = os.listdir(MC_DIR)
    except FileNotFoundError:
        return []
    found = []
    for n in names:
        p = os.path.join(MC_DIR, n)
        if ALT_RE.fullmatch(n) and os.path.isdir(p) and not os.path.islink(p):
            found.append(n)
    return sorted(found, reverse=True)


def dir_size(path):
    total = 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def alts_info():
    items = []
    for name in list_alts():
        try:
            t = time.strptime(name[len("data.alt-"):], "%Y%m%d-%H%M%S")
            date = fmt_date(t)
        except ValueError:
            date = "?"
        items.append({"name": name, "date": date, "size": dir_size(os.path.join(MC_DIR, name))})
    for it in items:
        it["size_h"] = human(it["size"])
    return items


def free_space():
    try:
        return human(shutil.disk_usage(MC_DIR).free)
    except OSError:
        return "?"


def container_status():
    rc, out = run_quiet([DOCKER, "ps", "-a", "--format", "{{.Names}}\t{{.Status}}"])
    found = {}
    if rc == 0:
        for line in out.splitlines():
            if "\t" in line:
                n, s = line.split("\t", 1)
                found[n] = s
    names = sorted(set(STOP_ORDER + START_ORDER))
    return [(n, found.get(n, _("not found") if rc == 0 else _("unknown"))) for n in names]


def run_quiet(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return p.returncode, (p.stdout + p.stderr).strip()
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


def safe_backup_path(name):
    if not isinstance(name, str) or not NAME_RE.match(name) or name != os.path.basename(name):
        raise JobError(_("Invalid file name."))
    path = os.path.join(BACKUPS, name)
    if os.path.islink(path) or not os.path.isfile(path):
        raise JobError(_("Archive not found."))
    if os.path.dirname(os.path.realpath(path)) != os.path.realpath(BACKUPS):
        raise JobError(_("Archive is outside the backup folder."))
    return path


def safe_alt_path(name):
    if not isinstance(name, str) or not ALT_RE.fullmatch(name):
        raise JobError(_("Invalid folder name."))
    path = os.path.join(MC_DIR, name)
    if os.path.islink(path) or not os.path.isdir(path):
        raise JobError(_("Previous state not found."))
    if os.path.dirname(os.path.realpath(path)) != os.path.realpath(MC_DIR):
        raise JobError(_("Folder is outside the data directory."))
    return path


def check_archive(path):
    p = subprocess.Popen(["tar", "-tzf", path], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True)
    n = 0
    marker = False
    for line in p.stdout:
        n += 1
        s = line.strip()
        if s.endswith("server.properties") or s.endswith("level.dat"):
            marker = True
    p.wait()
    if p.returncode != 0 or n == 0:
        raise JobError(_("Archive is corrupt or empty (tar -t fails). Nothing was changed."))
    if not marker:
        log(_("WARNING: Neither server.properties nor level.dat found in the archive."))
    return n


def extract(src, dest):
    rc, _out = run(["tar", "-xzf", src, "-C", dest])
    return rc


def chown_tree(path):
    rc, out = run(["chown", "-R", "%d:%d" % (DATA_UID, DATA_GID), path])
    if rc != 0:
        log(_("WARNING: chown failed, please check the permissions."))


def docker_stop(name, timeout):
    rc, out = run([DOCKER, "stop", "-t", str(timeout), name], timeout=int(timeout) + 60)
    if rc != 0:
        if "No such container" in out:
            log(_("Container %s does not exist, skipped.") % name)
        else:
            raise JobError(_("Container %s could not be stopped. Nothing was changed.") % name)


def docker_start(name):
    rc, out = run([DOCKER, "start", name], timeout=120)
    if rc != 0:
        log(_("WARNING: Container %s could not be started: %s") % (name, out[-200:]))


def prune_alts():
    alts = list_alts()
    for old in alts[KEEP_OLD:]:
        log(_("Deleting oldest previous state %s") % old)
        shutil.rmtree(os.path.join(MC_DIR, old), ignore_errors=True)


# ---------------------------------------------------------------- Jobs
def restore_job(name):
    total = 5 + len(STOP_ORDER) + len(START_ORDER)
    done = 0
    src = safe_backup_path(name)
    progress(done, total, _("Checking archive"))
    log(_("Checking archive %s …") % name)
    count = check_archive(src)
    done += 1
    log(_("Archive OK (%d entries).") % count)
    free = shutil.disk_usage(MC_DIR).free
    if free < os.path.getsize(src) * 2:
        raise JobError(_("Not enough free space (%s free).") % human(free))

    try:
        for c in STOP_ORDER:
            progress(done, total, _("Stopping %s") % c)
            docker_stop(c, MC_STOP_TIMEOUT if c == MC_CONTAINER else 30)
            done += 1
        progress(done, total, _("Saving current state"))

        alt = os.path.join(MC_DIR, "data.alt-" + time.strftime("%Y%m%d-%H%M%S"))
        had_data = os.path.isdir(DATA)
        if had_data:
            os.rename(DATA, alt)
            log(_("Current state saved to %s") % os.path.basename(alt))
        done += 1
        try:
            progress(done, total, _("Extracting backup"))
            os.mkdir(DATA, 0o755)
            try:
                os.chown(DATA, DATA_UID, DATA_GID)
            except OSError:
                pass
            if extract(src, DATA) != 0:
                raise JobError(_("Extraction failed."))
            chown_tree(DATA)
            if not os.listdir(DATA):
                raise JobError(_("The data folder is empty after extraction."))
            log(_("Extracted."))
            done += 2
        except BaseException:
            log(_("Rolling back to the previous state …"))
            shutil.rmtree(DATA, ignore_errors=True)
            if had_data:
                os.rename(alt, DATA)
                log(_("Previous state restored."))
            raise
        prune_alts()
    finally:
        for c in START_ORDER:
            progress(done, total, _("Starting %s") % c)
            docker_start(c)
            done += 1
    progress(total, total, _("Done"))
    log(_("Done. The server is starting now, this takes one to two minutes."))


def backup_now_job():
    progress(0, 1, _("Backup running"))
    log(_("Starting backup …"))
    rc, _out = run([DOCKER, "exec", BACKUP_CONTAINER, "backup", "now"], timeout=900)
    if rc != 0:
        raise JobError(_("Backup failed."))
    progress(1, 1, _("Done"))
    log(_("Backup finished."))


def delete_alt_job(names):
    total = 0
    for i, name in enumerate(names):
        path = safe_alt_path(name)
        size = dir_size(path)
        progress(i, len(names), _("Deleting %s") % name)
        log(_("Deleting %s (%s) …") % (name, human(size)))
        shutil.rmtree(path)
        if os.path.exists(path):
            raise JobError(_("%s could not be deleted completely.") % name)
        total += size
    progress(len(names), len(names), _("Done"))
    log(_("Done. %s freed.") % human(total))


def delete_all_alts_job():
    names = list_alts()
    if not names:
        log(_("No previous states found."))
        return
    delete_alt_job(names)


def start_job(kind, name, fn, *args):
    lang = cur_lang()
    with STATE_LOCK:
        if STATE["running"]:
            return False
        STATE.update(lang=lang, running=True, kind=kind, name=name, result=None, log=[], progress=None)

    def target():
        result = "ok"
        try:
            fn(*args)
        except JobError as e:
            log(_("ERROR: %s") % e)
            result = "error"
        except Exception as e:  # noqa: BLE001
            log(_("Unexpected error: %r") % (e,))
            result = "error"
        with STATE_LOCK:
            STATE["running"] = False
            STATE["result"] = result

    threading.Thread(target=target, daemon=True).start()
    return True


# ---------------------------------------------------------------- Sicherheit
@app.after_request
def headers(resp):
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if request.endpoint == "font":
        resp.headers["Cache-Control"] = "public, max-age=604800"
    else:
        resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
        "font-src 'self'; img-src data:; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'")
    return resp


def logged_in():
    return session.get("auth") is True


def check_csrf():
    sent = request.form.get("csrf", "")
    good = session.get("csrf", "")
    if not good or not hmac.compare_digest(sent.encode(), good.encode()):
        abort(400)


def require_login_json():
    if not logged_in():
        abort(401)


# ---------------------------------------------------------------- Seiten
# ---------------------------------------------------------------- Optik (Blockstil)
def _pixel_svg(size, scale, palette, seed):
    """Small pixel tile as SVG (own colour pattern, crisp edges)."""
    import random
    rnd = random.Random(seed)
    rects = []
    for y in range(size):
        for x in range(size):
            c = rnd.choice(palette)
            rects.append('<rect x="%d" y="%d" width="1" height="1" fill="%s"/>' % (x, y, c))
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
            'shape-rendering="crispEdges">%s</svg>' % (size * scale, size * scale, size, size, "".join(rects)))


def _data_uri(svg):
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


DIRT_URI = _data_uri(_pixel_svg(16, 4, ["#5a4129", "#614630", "#553c25", "#4d3621", "#684b33", "#594028"], 7))
ICON_URI = _data_uri(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" shape-rendering="crispEdges">'
    '<rect width="16" height="16" fill="#614630"/><rect width="16" height="5" fill="#5fa83a"/>'
    '<rect y="5" width="16" height="2" fill="#4c8a2b"/><rect x="3" y="9" width="3" height="3" fill="#553c25"/>'
    '<rect x="10" y="10" width="3" height="3" fill="#684b33"/></svg>')

BASE = """<!doctype html><html lang="{{ lang }}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Minecraft Backups</title>
<link rel="icon" href="{{ icon }}">
<style>
@font-face{font-family:"VT323";src:url("{{ url_for('font') }}") format("woff2");font-display:swap}
:root{--panel:#3a3a3a;--hi:#6e6e6e;--lo:#161616;--slot:#1b1b1b;--fg:#f2f2f2;--mut:#a9a9a9;--sh:#3f3f3f;
--btn:#707070;--btn-hi:#b0b0b0;--btn-lo:#3b3b3b;--btn-hover:#7d8ec9;
--grn:#4c8a2b;--grn-hi:#86cf52;--grn-lo:#27460f;--red:#9a3328;--red-hi:#e0766a;--red-lo:#4f170f;
--ok:#7fe03a;--bad:#ff7b6b;--gold:#ffd24a}
*{box-sizing:border-box}
html{background:#2b1f14}
body{margin:0;color:var(--fg);font:22px/1.25 "VT323",ui-monospace,Menlo,Consolas,monospace;
background:#2b1f14 url("{{ dirt }}") repeat;image-rendering:pixelated;min-height:100vh}
body::before{content:"";position:fixed;inset:0;background:rgba(0,0,0,.45);pointer-events:none;z-index:-1}
main{max-width:820px;margin:0 auto;padding:22px 14px 28px}
h1{font-size:44px;line-height:1;margin:0;font-weight:400;text-shadow:3px 3px 0 #000;letter-spacing:1px}
h1 em{font-style:normal;color:var(--grn-hi)}
.sub{color:var(--gold);text-shadow:2px 2px 0 #000;margin-top:4px}
.mut{color:var(--mut)}
.panel{background:var(--panel);margin:18px 0;padding:14px;border:4px solid #000;
box-shadow:inset 3px 3px 0 var(--hi),inset -3px -3px 0 var(--lo)}
.panel>.row:first-child b,.panel>summary b,.panel h2{font-size:28px;font-weight:400;text-shadow:2px 2px 0 var(--sh)}
b{font-weight:400}
.row{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap}
.slot{background:var(--slot);border:3px solid #000;box-shadow:inset 3px 3px 0 #000,inset -3px -3px 0 #4a4a4a;padding:8px 12px}
button,.btn{font:inherit;color:#fff;text-shadow:2px 2px 0 var(--sh);cursor:pointer;background:var(--btn);
border:3px solid #000;padding:3px 14px 5px;box-shadow:inset 3px 3px 0 var(--btn-hi),inset -3px -3px 0 var(--btn-lo)}
button:hover:not(:disabled){background:var(--btn-hover);color:#ffffa0}
button:active:not(:disabled){box-shadow:inset 3px 3px 0 var(--btn-lo),inset -3px -3px 0 var(--btn-hi)}
button.go{background:var(--grn);box-shadow:inset 3px 3px 0 var(--grn-hi),inset -3px -3px 0 var(--grn-lo)}
button.go:hover:not(:disabled){background:#5da636}
button.del{background:var(--red);box-shadow:inset 3px 3px 0 var(--red-hi),inset -3px -3px 0 var(--red-lo)}
button.del:hover:not(:disabled){background:#b4402f}
button:disabled{background:#4a4a4a;color:#888;text-shadow:none;cursor:not-allowed;box-shadow:inset 3px 3px 0 #5c5c5c,inset -3px -3px 0 #2c2c2c}
input[type=password]{font:inherit;color:#fff;background:#000;border:3px solid #a0a0a0;padding:6px 10px;width:100%}
input[type=password]:focus{outline:0;border-color:#fff}
table{width:100%;border-collapse:collapse;margin-top:8px}
th{color:var(--mut);font-weight:400;text-align:left;padding:2px 8px}
td{padding:6px 8px;border-top:3px solid #000;vertical-align:middle}
td.r,th.r{text-align:right}
td form{margin:0}
.tag{display:inline-block;font-size:18px;line-height:1;padding:3px 7px 4px;margin-left:6px;border:2px solid #000;vertical-align:middle;
background:var(--grn);color:#fff;text-shadow:1px 1px 0 #000}
.tag.v{background:#3d5fa8}.tag.new{background:#a07a14}
.fname{color:var(--mut);font-size:18px;word-break:break-all}
details.day{margin:10px 0 0}
details.day>summary{list-style:none;cursor:pointer;display:flex;justify-content:space-between;gap:10px;align-items:center;
background:#2a2a2a;border:3px solid #000;box-shadow:inset 3px 3px 0 #555,inset -3px -3px 0 #0f0f0f;padding:6px 12px;font-size:24px}
details.day>summary::-webkit-details-marker{display:none}
details.day>summary::before{content:"\\25B6";font-size:16px;margin-right:8px;color:var(--gold)}
details.day[open]>summary::before{content:"\\25BC"}
details.day>summary:hover{background:#343434}
details.day>summary>span:first-of-type{flex:1}
details.day .meta{color:var(--mut);font-size:19px}
details.day table{margin-top:0}
.ok{color:var(--ok)}.bad{color:var(--bad)}
.xp{height:22px;background:#000;border:3px solid #000;box-shadow:0 0 0 3px #555;margin:12px 3px 6px;position:relative}
.xp i{display:block;height:100%;width:0;background:linear-gradient(#b6f26b,#7fd02e 55%,#4f9a1b);transition:width .5s steps(12)}
.xp.busy i{animation:pulse 1s steps(2) infinite}
@keyframes pulse{50%{filter:brightness(1.25)}}
.steplabel{text-align:center;color:var(--ok);text-shadow:2px 2px 0 #000}
pre{background:#000;border:3px solid #000;box-shadow:inset 0 0 0 3px #3a3a3a;padding:10px;max-height:280px;overflow:auto;
font:18px/1.25 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;color:#d8ffc0;margin:10px 0 0}
footer{margin-top:26px;text-align:center;color:#d8d0c4;text-shadow:2px 2px 0 #000;font-size:19px}
footer span{background:rgba(0,0,0,.55);padding:3px 10px;border:2px solid #000}
@media(max-width:560px){h1{font-size:34px}td.hide{display:none}.panel{padding:10px}body{font-size:21px}td,th{padding:6px 3px}.fname{font-size:16px}footer{font-size:16px}footer span{display:inline-block}}
</style></head><body><main>{{ body|safe }}
<footer><span>{{ version }}</span></footer></main></body></html>"""

LOGIN = """
<h1>Minecraft <em>Backups</em></h1><div class="sub">{{ _("Login required") }}</div>
<form class="panel" method="post" action="{{ url_for('login') }}">
<p style="margin-top:0"><input type="password" name="password" placeholder="{{ _('Password') }}" autofocus required></p>
{% if error %}<p class="bad">{{ error }}</p>{% endif %}
<button class="go">{{ _("Log in") }}</button></form>"""

INDEX = """
<div class="row"><div><h1>Minecraft <em>Backups</em></h1><div class="sub">{{ _("Restore & clean up your world") }}</div></div>
<form method="post" action="{{ url_for('logout') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><button>{{ _("Log out") }}</button></form></div>

<div class="panel"><div class="row"><b>Container</b></div>
<div class="slot" style="margin-top:8px">{% for n,s in containers %}<div class="row"><span>{{ n }}</span><span class="{{ 'ok' if 'Up' in s else 'bad' }}">{{ s }}</span></div>{% endfor %}</div></div>

<div class="panel" id="jobbox" style="display:none"><div class="row"><b id="jobtitle">{{ _("Working …") }}</b>
<button id="reload" style="display:none" onclick="location.reload()">{{ _("Reload") }}</button></div>
<div class="xp busy" id="xp"><i id="xpbar"></i></div><div class="steplabel" id="steplabel"></div><pre id="joblog"></pre></div>

<div class="panel"><div class="row"><b>Backups ({{ backups|length }})</b>
<form method="post" action="{{ url_for('backup_now') }}" onsubmit='return confirm({{ _('Create a backup now?')|tojson }})'>
<input type="hidden" name="csrf" value="{{ csrf }}"><button class="act go">{{ _("Back up now") }}</button></form></div>
{% for g in groups %}<details class="day"{% if loop.index <= 2 %} open{% endif %}><summary><span>{{ g.label }}</span><span class="meta">{{ g.count }} · {{ g.size_h }}</span></summary>
<table>{% for b in g.rows %}<tr><td><b>{{ b.time }}</b>{% if b.mc %}<span class="tag v">{{ b.mc }}</span>{% endif %}{% if b is sameas backups[0] %}<span class="tag new">{{ _("latest") }}</span>{% endif %}
<div class="fname">{{ b.name }}</div></td><td class="r hide">{{ b.size_h }}</td>
<td class="r"><form method="post" action="{{ url_for('restore') }}" onsubmit='return confirm({{ (_('Stop the server and restore the state from %s?\\n\\nThe current state is kept as data.alt-…') % b.date)|tojson }})'>
<input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="name" value="{{ b.name }}"><button class="act go">{{ _("Restore") }}</button></form></td></tr>{% endfor %}</table></details>
{% else %}<p class="mut">{{ _("No archives found.") }}</p>{% endfor %}</div>

<div class="panel"><div class="row"><b>{{ _("Previous states") }} ({{ alts|length }})</b>
{% if alts %}<form method="post" action="{{ url_for('delete_alt_all') }}" onsubmit='return confirm({{ (_('Permanently delete all %d previous states (%s)?\\n\\nThis cannot be undone.') % (alts|length, alts_total))|tojson }})'>
<input type="hidden" name="csrf" value="{{ csrf }}"><button class="act del">{{ _("Delete all") }}</button></form>{% endif %}</div>
<p class="mut" style="margin:6px 0 4px">{{ _("Before every restore the current state is kept here; the latest %d are retained automatically. Free space: %s.") % (keep, free) }}</p>
{% if alts %}<table><tr><th>{{ _("Folder") }}</th><th>{{ _("Created") }}</th><th class="r">{{ _("Size") }}</th><th></th></tr>
{% for a in alts %}<tr><td class="fname" style="color:var(--fg)">{{ a.name }}</td><td>{{ a.date }}</td><td class="r">{{ a.size_h }}</td>
<td class="r"><form method="post" action="{{ url_for('delete_alt') }}" onsubmit='return confirm({{ (_('Permanently delete %s (%s)?\\n\\nThis cannot be undone.') % (a.name, a.size_h))|tojson }})'>
<input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="name" value="{{ a.name }}"><button class="act del">{{ _("Delete") }}</button></form></td></tr>{% endfor %}</table>
{% else %}<p class="mut" style="margin:0">{{ _("none") }}</p>{% endif %}</div>

<script>
const T_WORK={{ _('Working …')|tojson }},T_OK={{ _('Done')|tojson }},T_ERR={{ _('Failed')|tojson }};
const box=document.getElementById('jobbox'),pre=document.getElementById('joblog'),title=document.getElementById('jobtitle'),rl=document.getElementById('reload'),
xp=document.getElementById('xp'),bar=document.getElementById('xpbar'),lbl=document.getElementById('steplabel');
async function poll(){
  try{const r=await fetch('{{ url_for("status") }}');if(!r.ok)return;const s=await r.json();
    if(s.running||s.log.length){box.style.display='block';pre.textContent=s.log.join('\\n');pre.scrollTop=pre.scrollHeight;}
    document.querySelectorAll('button.act').forEach(b=>b.disabled=s.running);
    const p=s.progress;
    if(p&&p.total){bar.style.width=Math.round(100*p.done/p.total)+'%';lbl.textContent=p.label+' ('+p.done+'/'+p.total+')';}
    xp.classList.toggle('busy',s.running);
    if(s.running){title.textContent=T_WORK;}
    else if(s.result){title.innerHTML=s.result==='ok'?'<span class="ok">'+T_OK+'</span>':'<span class="bad">'+T_ERR+'</span>';rl.style.display='inline-block';
      if(s.result==='ok'){bar.style.width='100%';lbl.textContent=T_OK;}else{bar.style.background='#c0392b';}}
  }catch(e){}
}
poll();setInterval(poll,2000);
</script>"""


def version_text():
    parts = ["Restore UI v" + APP_VERSION]
    if BUILD_SHA:
        parts.append("Build " + BUILD_SHA)
    if BUILD_DATE:
        parts.append(BUILD_DATE[:10])
    return " · ".join(parts)


def page(template, **ctx):
    body = render_template_string(template, _=_, lang=cur_lang(), **ctx)
    return render_template_string(BASE, body=body, version=version_text(), lang=cur_lang(), _=_,
                                  dirt=DIRT_URI, icon=ICON_URI)


def client_ip():
    return request.remote_addr or "?"


@app.route("/login", methods=["GET", "POST"])
def login():
    ip = client_ip()
    now = time.time()
    rec = FAILS.get(ip)
    if rec and rec[2] > now:
        return page(LOGIN, error=_("Too many attempts. Please try again later.")), 429
    if request.method == "POST":
        pw = request.form.get("password", "")
        if hmac.compare_digest(pw.encode(), PASSWORD.encode()):
            FAILS.pop(ip, None)
            session.clear()
            session["auth"] = True
            session["csrf"] = secrets.token_hex(16)
            return redirect(url_for("index"))
        rec = FAILS.get(ip)
        if not rec or now - rec[1] > 300:
            rec = [0, now, 0]
        rec[0] += 1
        if rec[0] >= 5:
            rec[2] = now + 300
            rec[0] = 0
            rec[1] = now
        FAILS[ip] = rec
        time.sleep(1)
        return page(LOGIN, error=_("Wrong password.")), 401
    return page(LOGIN, error=None)


@app.route("/logout", methods=["POST"])
def logout():
    if logged_in():
        check_csrf()
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
def index():
    if not logged_in():
        return redirect(url_for("login"))
    alts = alts_info()
    backups = list_backups()
    return page(INDEX, csrf=session["csrf"], backups=backups, groups=group_backups(backups), alts=alts,
                alts_total=human(sum(a["size"] for a in alts)), free=free_space(),
                containers=container_status(), keep=KEEP_OLD)


@app.route("/restore", methods=["POST"])
def restore():
    if not logged_in():
        abort(401)
    check_csrf()
    name = request.form.get("name", "")
    try:
        safe_backup_path(name)
    except JobError:
        abort(400)
    start_job("restore", name, restore_job, name)
    return redirect(url_for("index"))


@app.route("/backup-now", methods=["POST"])
def backup_now():
    if not logged_in():
        abort(401)
    check_csrf()
    start_job("backup", None, backup_now_job)
    return redirect(url_for("index"))


@app.route("/delete-alt", methods=["POST"])
def delete_alt():
    if not logged_in():
        abort(401)
    check_csrf()
    name = request.form.get("name", "")
    try:
        safe_alt_path(name)
    except JobError:
        abort(400)
    start_job("cleanup", name, delete_alt_job, [name])
    return redirect(url_for("index"))


@app.route("/delete-alt-all", methods=["POST"])
def delete_alt_all():
    if not logged_in():
        abort(401)
    check_csrf()
    start_job("cleanup", None, delete_all_alts_job)
    return redirect(url_for("index"))


@app.route("/status")
def status():
    require_login_json()
    with STATE_LOCK:
        return jsonify(running=STATE["running"], kind=STATE["kind"], name=STATE["name"],
                       result=STATE["result"], log=list(STATE["log"]),
                       progress=STATE["progress"])


@app.route("/font.woff2")
def font():
    return send_from_directory(STATIC_DIR, "vt323.woff2", mimetype="font/woff2")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
