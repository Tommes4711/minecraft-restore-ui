import importlib
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import io

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, ".."))


def make_env(tmp):
    mc = os.path.join(tmp, "mc")
    os.makedirs(os.path.join(mc, "data"))
    os.makedirs(os.path.join(mc, "backups"))
    open(os.path.join(mc, "data", "NEU_VOR_RESTORE.txt"), "w").write("aktueller stand")
    # gutes Archiv
    src = os.path.join(tmp, "payload")
    os.makedirs(os.path.join(src, "world"))
    open(os.path.join(src, "server.properties"), "w").write("motd=alt\n")
    open(os.path.join(src, "world", "level.dat"), "w").write("x")
    good = os.path.join(mc, "backups", "world-20261204-163229.tar.gz")
    with tarfile.open(good, "w:gz") as t:
        t.add(src, arcname=".")
    # kaputtes Archiv
    bad = os.path.join(mc, "backups", "world-20261210-000000.tar.gz")
    raw = open(good, "rb").read()
    open(bad, "wb").write(raw[: len(raw) // 2])
    return mc


def load_app(mc, log, fail="", lang="de"):
    os.environ.update(MC_DIR=mc, APP_PASSWORD="geheim123", DOCKER_BIN=os.path.join(HERE, "fakedocker.sh"),
                      FAKE_LOG=log, FAKE_FAIL=fail, DATA_UID=str(os.getuid()), DATA_GID=str(os.getgid()),
                      KEEP_OLD="2", UI_LANG=lang)
    sys.path.insert(0, SRC)
    if "app" in sys.modules:
        del sys.modules["app"]
    import app as a
    return a


def login(c):
    r = c.post("/login", data={"password": "geheim123"})
    assert r.status_code == 302, r.status_code
    with c.session_transaction() as s:
        return s["csrf"]


def wait_done(a, timeout=20):
    t = time.time()
    while time.time() - t < timeout:
        with a.STATE_LOCK:
            if not a.STATE["running"] and a.STATE["result"]:
                return a.STATE["result"]
        time.sleep(0.1)
    raise AssertionError("Job wurde nicht fertig")


def calls(log):
    return [l.strip() for l in open(log)] if os.path.exists(log) else []


def test_no_password():
    env = dict(os.environ, APP_PASSWORD="", MC_DIR="/tmp")
    p = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0,'{SRC}'); import app"],
                       env=env, capture_output=True, text=True)
    assert p.returncode != 0 and "APP_PASSWORD" in (p.stderr + p.stdout), p
    print("OK  ohne Passwort startet die App nicht")


def test_auth_and_csrf():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        log = os.path.join(tmp, "docker.log")
        a = load_app(mc, log)
        c = a.app.test_client()
        r = c.get("/")
        assert r.status_code == 302 and "/login" in r.headers["Location"]
        assert c.get("/status").status_code == 401
        assert c.post("/restore", data={"name": "world-20261204-163229.tar.gz"}).status_code == 401
        assert c.post("/login", data={"password": "falsch"}).status_code == 401
        csrf = login(c)
        r = c.get("/")
        assert r.status_code == 200 and b"world-20261204-163229.tar.gz" in r.data
        # ohne / mit falschem CSRF-Token
        assert c.post("/restore", data={"name": "world-20261204-163229.tar.gz"}).status_code == 400
        assert c.post("/restore", data={"name": "world-20261204-163229.tar.gz", "csrf": "x"}).status_code == 400
        assert not any(l.startswith("stop") for l in calls(log)), calls(log)
        print("OK  Login-Pflicht, CSRF-Schutz, keine Docker-Aufrufe bei abgelehnten Anfragen")


def test_path_traversal():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        log = os.path.join(tmp, "docker.log")
        a = load_app(mc, log)
        c = a.app.test_client()
        csrf = login(c)
        for name in ["../data/server.properties", "..%2f..%2fetc%2fpasswd", "/etc/passwd",
                     "world-1.tar.gz/../../x.tar.gz", "nicht-da.tar.gz", "world-20261204-163229.tar.gz;rm"]:
            r = c.post("/restore", data={"name": name, "csrf": csrf})
            assert r.status_code == 400, (name, r.status_code)
        # Symlink auf fremde Datei
        os.symlink("/etc/hostname", os.path.join(mc, "backups", "link.tar.gz"))
        assert c.post("/restore", data={"name": "link.tar.gz", "csrf": csrf}).status_code == 400
        assert calls(log) == [], calls(log)
        print("OK  Pfad-Tricks und Symlinks werden abgelehnt")


def test_corrupt_archive_untouched():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        log = os.path.join(tmp, "docker.log")
        a = load_app(mc, log)
        c = a.app.test_client()
        csrf = login(c)
        c.post("/restore", data={"name": "world-20261210-000000.tar.gz", "csrf": csrf})
        assert wait_done(a) == "error"
        assert os.path.exists(os.path.join(mc, "data", "NEU_VOR_RESTORE.txt"))
        assert calls(log) == [], "bei kaputtem Archiv darf kein Container angefasst werden"
        assert a.list_alts() == []
        print("OK  kaputtes Archiv: Daten unverändert, keine Container gestoppt")


def test_restore_ok_order_and_prune():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        for i in range(4):  # alte Zwischenstände
            os.makedirs(os.path.join(mc, f"data.alt-2026120{i+1}-120000"))
        os.makedirs(os.path.join(mc, "data.alt"))  # alter manueller Ordner darf nie gelöscht werden
        log = os.path.join(tmp, "docker.log")
        a = load_app(mc, log)
        c = a.app.test_client()
        csrf = login(c)
        c.post("/restore", data={"name": "world-20261204-163229.tar.gz", "csrf": csrf})
        assert wait_done(a) == "ok", a.STATE["log"]
        d = os.path.join(mc, "data")
        assert open(os.path.join(d, "server.properties")).read() == "motd=alt\n"
        assert os.path.exists(os.path.join(d, "world", "level.dat"))
        assert not os.path.exists(os.path.join(d, "NEU_VOR_RESTORE.txt"))
        alts = a.list_alts()
        assert len(alts) == 2, alts
        newest = alts[0]
        assert os.path.exists(os.path.join(mc, newest, "NEU_VOR_RESTORE.txt")), "alter Stand muss gesichert sein"
        assert os.path.isdir(os.path.join(mc, "data.alt")), "manuelles data.alt wurde fälschlich gelöscht"
        cl = calls(log)
        stops = [l for l in cl if l.startswith("stop")]
        starts = [l for l in cl if l.startswith("start")]
        assert [s.split()[-1] for s in stops] == ["minecraft-backup", "playit", "minecraft"], stops
        assert "-t 120" in stops[-1]
        assert [s.split()[-1] for s in starts] == ["minecraft", "playit", "minecraft-backup"], starts
        assert cl.index(stops[-1]) < cl.index(starts[0])
        print("OK  Restore: richtige Reihenfolge, alter Stand gesichert, Pruning behält 2, data.alt unangetastet")


def test_stop_failure_aborts():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        log = os.path.join(tmp, "docker.log")
        a = load_app(mc, log, fail="stop -t 120 minecraft")
        c = a.app.test_client()
        csrf = login(c)
        c.post("/restore", data={"name": "world-20261204-163229.tar.gz", "csrf": csrf})
        assert wait_done(a) == "error"
        assert os.path.exists(os.path.join(mc, "data", "NEU_VOR_RESTORE.txt"))
        assert a.list_alts() == []
        starts = [l.split()[-1] for l in calls(log) if l.startswith("start")]
        assert starts == ["minecraft", "playit", "minecraft-backup"], "nach Abbruch müssen Container wieder starten"
        print("OK  Stopp schlägt fehl: Daten unverändert, Container werden wieder gestartet")


def test_extract_failure_rolls_back():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        log = os.path.join(tmp, "docker.log")
        a = load_app(mc, log)

        def broken(src, dest):
            open(os.path.join(dest, "halb.txt"), "w").write("teil")
            return 2
        a.extract = broken
        c = a.app.test_client()
        csrf = login(c)
        c.post("/restore", data={"name": "world-20261204-163229.tar.gz", "csrf": csrf})
        assert wait_done(a) == "error"
        d = os.path.join(mc, "data")
        assert os.path.exists(os.path.join(d, "NEU_VOR_RESTORE.txt")), "Rollback muss alten Stand zurückbringen"
        assert not os.path.exists(os.path.join(d, "halb.txt"))
        assert a.list_alts() == []
        starts = [l.split()[-1] for l in calls(log) if l.startswith("start")]
        assert starts == ["minecraft", "playit", "minecraft-backup"]
        print("OK  Entpacken schlägt fehl: Rollback auf alten Stand, Container laufen wieder")


def make_alts(mc):
    for ts, size in [("20261209-120000", 3000), ("20261210-120000", 5000), ("20261211-111150", 7000)]:
        d = os.path.join(mc, "data.alt-" + ts)
        os.makedirs(os.path.join(d, "world"))
        open(os.path.join(d, "world", "level.dat"), "wb").write(b"x" * size)
    os.makedirs(os.path.join(mc, "data.alt"))  # von Hand angelegt: darf nie angefasst werden
    open(os.path.join(mc, "data.alt", "meins.txt"), "w").write("wichtig")


def test_cleanup_single_and_rejections():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        make_alts(mc)
        log = os.path.join(tmp, "docker.log")
        a = load_app(mc, log)
        c = a.app.test_client()
        assert c.post("/delete-alt", data={"name": "data.alt-20261209-120000"}).status_code == 401
        csrf = login(c)
        assert c.post("/delete-alt", data={"name": "data.alt-20261209-120000"}).status_code == 400
        html = c.get("/").get_data(as_text=True)
        assert "Zwischenstände (3)" in html and "data.alt-20261210-120000" in html and "Alle löschen" in html
        for name in ["data", "data.alt", "data.alt-../data", "../data", "data.alt-20261209-120000/..",
                     "data.alt-20261209-120000\n", "backups", "data.alt-99999999-999999", ""]:
            r = c.post("/delete-alt", data={"name": name, "csrf": csrf})
            assert r.status_code == 400, (name, r.status_code)
        # Symlink auf fremden Ordner: wird weder angezeigt noch gelöscht
        os.symlink(os.path.join(tmp, "payload"), os.path.join(mc, "data.alt-20261208-000000"))
        assert c.post("/delete-alt", data={"name": "data.alt-20261208-000000", "csrf": csrf}).status_code == 400
        assert os.path.exists(os.path.join(tmp, "payload", "server.properties"))
        assert len(a.list_alts()) == 3
        # einzeln löschen
        assert c.post("/delete-alt", data={"name": "data.alt-20261210-120000", "csrf": csrf}).status_code == 302
        assert wait_done(a) == "ok", a.STATE["log"]
        assert a.list_alts() == ["data.alt-20261211-111150", "data.alt-20261209-120000"]
        assert os.path.exists(os.path.join(mc, "data", "NEU_VOR_RESTORE.txt"))
        assert open(os.path.join(mc, "data.alt", "meins.txt")).read() == "wichtig"
        assert any("freigegeben" in l for l in a.STATE["log"]), a.STATE["log"]
        assert not [c for c in calls(log) if any(w in c for w in ("stop", "start", "kill", "rm "))], \
            "Aufräumen darf keine Container anfassen"
        print("OK  Aufräumen einzeln: nur der gewählte Ordner weg, data/ und manuelles data.alt unangetastet, Symlinks und Pfad-Tricks abgelehnt")


def test_cleanup_all_and_busy():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        make_alts(mc)
        log = os.path.join(tmp, "docker.log")
        a = load_app(mc, log)
        c = a.app.test_client()
        csrf = login(c)
        assert c.post("/delete-alt-all", data={}).status_code == 400
        assert len(a.list_alts()) == 3
        with a.STATE_LOCK:
            a.STATE["running"] = True
        c.post("/delete-alt-all", data={"csrf": csrf})
        assert len(a.list_alts()) == 3, "während eines laufenden Vorgangs darf nichts gelöscht werden"
        with a.STATE_LOCK:
            a.STATE["running"] = False
        c.post("/delete-alt-all", data={"csrf": csrf})
        assert wait_done(a) == "ok", a.STATE["log"]
        assert a.list_alts() == []
        assert os.path.isdir(os.path.join(mc, "data")) and os.path.isdir(os.path.join(mc, "data.alt"))
        assert len(os.listdir(os.path.join(mc, "backups"))) == 2, "Backups dürfen nie gelöscht werden"
        c.post("/delete-alt-all", data={"csrf": csrf})
        assert wait_done(a) == "ok"
        assert any("Keine Zwischenstände" in l for l in a.STATE["log"])
        assert "keine" in c.get("/").get_data(as_text=True)
        print("OK  Alle aufräumen: nur data.alt-<Zeitstempel> weg, Backups und data/ bleiben, kein Löschen während eines Vorgangs")


def test_log_keeps_whole_lines():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        a = load_app(mc, os.path.join(tmp, "docker.log"))
        lines = ["2026-12-11T11:06:%02d+0100 INFO Command executed successfully rcon-cli step-%d" % (i, i)
                 for i in range(30)]

        class P:
            returncode = 0
            stdout = "\n".join(lines)
            stderr = ""
        orig = a.subprocess.run
        a.subprocess.run = lambda *x, **k: P()
        try:
            a.run(["docker", "exec", "x"])
        finally:
            a.subprocess.run = orig
        with a.STATE_LOCK:
            logged = [l.split("] ", 1)[1] for l in a.STATE["log"]]
        assert logged[0] == "$ docker exec x", logged[0]
        body = [l for l in logged[1:] if not l.startswith("…")]
        assert body == lines[-15:], body
        print("OK  Protokoll zeigt nur ganze Zeilen (kein abgeschnittenes 'f' mehr)")


def test_design_version_grouping_font():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        bk = os.path.join(mc, "backups")
        now = time.time()
        for name, age in [("world-26.4-20261211-110642.tar.gz", 60), ("world-20261210-202704.tar.gz", 86400 + 60),
                          ("world-20261201-120000.tar.gz", 10 * 86400)]:
            p = os.path.join(bk, name)
            open(p, "wb").write(b"x")
            os.utime(p, (now - age, now - age))
        env_keep = dict(os.environ)
        os.environ["BUILD_SHA"] = "abcdef1234567"
        os.environ["BUILD_DATE"] = "2026-12-11T13:50:00+01:00"
        try:
            a = load_app(mc, os.path.join(tmp, "docker.log"))
        finally:
            os.environ.clear(); os.environ.update(env_keep)
        c = a.app.test_client()
        html = c.get("/login").get_data(as_text=True)
        assert "Restore UI v" + a.APP_VERSION in html and "Build abcdef1" in html and "2026-12-11" in html
        font = c.get("/font.woff2")
        assert font.status_code == 200 and font.mimetype == "font/woff2" and font.data[:4] == b"wOF2"
        assert "max-age" in font.headers["Cache-Control"]
        assert "font-src 'self'" in font.headers["Content-Security-Policy"]
        login(c)
        html = c.get("/").get_data(as_text=True)
        assert "Heute" in html and "Gestern" in html, html[:300]
        assert 'class="tag v">26.4<' in html and "neuestes" in html
        assert html.count("<details") >= 3
        groups = a.group_backups(a.list_backups())
        assert [g["label"] for g in groups][:2] == ["Heute", "Gestern"] and groups[2]["label"][2] == " "
        assert c.get("/status").get_json()["progress"] is None
        print("OK  Version/Build-Anzeige, Schrift, Gruppierung nach Tag (Heute/Gestern/Datum), Minecraft-Version als Tag")


def test_progress_reported():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        a = load_app(mc, os.path.join(tmp, "docker.log"))
        c = a.app.test_client()
        csrf = login(c)
        name = sorted(os.listdir(os.path.join(mc, "backups")))[0]
        c.post("/restore", data={"name": name, "csrf": csrf})
        assert wait_done(a) == "ok", a.STATE["log"]
        pr = c.get("/status").get_json()["progress"]
        assert pr and pr["done"] == pr["total"] and pr["label"] == "Fertig", pr
        print("OK  Fortschritt (XP-Leiste) wird bis 100 % gemeldet")


def test_language_switch():
    import re
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        a = load_app(mc, os.path.join(tmp, "docker.log"), lang="")
        src = open(os.path.join(SRC, "app.py")).read()
        # jede Übersetzung im Code hat einen deutschen Text
        for m in re.findall(r'_\("([^"]+)"\)', src):
            assert m in a.DE, "Übersetzung fehlt: " + m
        c = a.app.test_client()
        assert 'lang="en"' in c.get("/login").get_data(as_text=True), "ohne Header: Englisch"
        h = c.get("/login", headers={"Accept-Language": "de-DE,de;q=0.9,en;q=0.8"}).get_data(as_text=True)
        assert 'lang="de"' in h and "Anmeldung erforderlich" in h
        h = c.get("/login", headers={"Accept-Language": "fr-FR,fr;q=0.9"}).get_data(as_text=True)
        assert 'lang="en"' in h and "Login required" in h
        # Englische Oberfläche und englisches Protokoll, keine deutschen Reste
        csrf = login(c)
        html = c.get("/").get_data(as_text=True)
        for word in ("Zwischenst", "Wiederherstellen", "löschen", "Abmelden", "Heute", "Größe", "Backup jetzt"):
            assert word not in html, word
        assert "Previous states (0)" in html and "Restore" in html and "Back up now" in html and "Log out" in html
        # Rückfragen (confirm) sind gültiges JS in einem einfach zitierten Attribut
        assert html.count("onsubmit=") == len(re.findall(r"onsubmit='return confirm\(\"[^'\"]*\"\)'", html)) >= 3
        assert "const box=" in html and "const T_WORK=" in html
        name = "world-20261204-163229.tar.gz"
        c.post("/restore", data={"name": name, "csrf": csrf})
        assert wait_done(a) == "ok", a.STATE["log"]
        log = "\n".join(c.get("/status").get_json()["log"])
        assert "Checking archive" in log and "Done. The server is starting" in log and "Prüfe" not in log, log
        # UI_LANG erzwingt die Sprache unabhängig vom Browser
        b = load_app(mc, os.path.join(tmp, "docker.log"), lang="de")
        h = b.app.test_client().get("/login", headers={"Accept-Language": "en"}).get_data(as_text=True)
        assert 'lang="de"' in h
        print("OK  Sprache: Browser-Sprache (de/en), UI_LANG erzwingt, englisches Protokoll, vollständige Übersetzungstabelle")


def test_busy_and_backup_now_and_lockout():
    with tempfile.TemporaryDirectory() as tmp:
        mc = make_env(tmp)
        log = os.path.join(tmp, "docker.log")
        a = load_app(mc, log)
        c = a.app.test_client()
        csrf = login(c)
        c.post("/backup-now", data={"csrf": csrf})
        assert wait_done(a) == "ok"
        assert "exec minecraft-backup backup now" in calls(log)
        # parallele Jobs werden abgelehnt
        with a.STATE_LOCK:
            a.STATE["running"] = True
        assert a.start_job("x", None, lambda: None) is False
        with a.STATE_LOCK:
            a.STATE["running"] = False
        # Sperre nach 5 Fehlversuchen
        c2 = a.app.test_client()
        codes = []
        a.time.sleep = lambda s: None
        for _ in range(7):
            codes.append(c2.post("/login", data={"password": "x"}).status_code)
        assert codes[:5] == [401] * 5 and codes[5] == 429, codes
        assert c2.post("/login", data={"password": "geheim123"}).status_code == 429
        print("OK  Backup jetzt, kein paralleler Job, Login-Sperre nach 5 Fehlversuchen:", codes)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ALLE TESTS BESTANDEN")
