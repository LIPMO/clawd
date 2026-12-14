"""Serveur HTTP de Clawd : API JSON + interface web (port 9090 par défaut)."""
import argparse
import hmac
import json
import logging
import mimetypes
import os
import sys
import time
import traceback
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import APP_DIR, IS_WINDOWS, VERSION, WEB_DIR, ClawdError
from . import control, files, sysinfo
from .config import config_path, load_config, save_config
from .wander import Wanderer

log = logging.getLogger("clawd")
ROUTES = {}
CHUNK = 256 * 1024


def route(method, path, perm=None):
    def deco(fn):
        ROUTES[(method, path)] = (fn, perm)
        return fn
    return deco


class ClawdServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, cfg):
        self.cfg = cfg
        self.sampler = sysinfo.Sampler()
        self.wanderer = Wanderer()
        self.activity = deque(maxlen=500)
        self.failures = {}
        super().__init__((cfg["host"], int(cfg["port"])), Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = f"Clawd/{VERSION}"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------------ utilitaires

    def log_message(self, fmt, *args):
        log.debug("%s - %s", self.client_address[0], fmt % args)

    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_bytes(self, data, ctype, extra=None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def body_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 10 * 1024 * 1024:
            raise ClawdError("Requête trop volumineuse", 413)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ClawdError("JSON invalide", 400)
        if not isinstance(data, dict):
            raise ClawdError("JSON invalide", 400)
        return data

    def audit(self, action, detail=""):
        entry = {"t": time.time(), "ip": self.client_address[0], "action": action, "detail": str(detail)[:500]}
        self.server.activity.append(entry)
        log.info("[%s] %s %s", entry["ip"], action, entry["detail"])

    def q(self, name, default=None):
        return self.query.get(name, default)

    # ------------------------------------------------------------------ routage

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def _dispatch(self, method):
        url = urlparse(self.path)
        self.query = {k: v[-1] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        path = url.path.rstrip("/") or "/"
        try:
            if path.startswith("/api/"):
                if path != "/api/ping" and not self._authorized():
                    return
                entry = ROUTES.get((method, path))
                if not entry:
                    raise ClawdError("Route inconnue", 404)
                fn, perm = entry
                if perm and not self.server.cfg.get(perm, True):
                    raise ClawdError("Fonction désactivée dans config.json (" + perm + ")", 403)
                fn(self)
            elif method == "GET":
                self._static(path)
            else:
                raise ClawdError("Méthode non permise", 405)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except Exception as exc:  # noqa: BLE001
            self.close_connection = True
            status, msg = _error_info(exc)
            if status >= 500:
                log.error("Erreur sur %s : %s", self.path, traceback.format_exc())
            try:
                self.send_json({"error": msg}, status)
            except OSError:
                pass

    def _authorized(self):
        ip, now = self.client_address[0], time.time()
        fails = [t for t in self.server.failures.get(ip, []) if now - t < 300]
        if len(fails) >= 10:
            self.close_connection = True
            self.send_json({"error": "Trop de tentatives ratées, réessaie dans 5 minutes."}, 429)
            return False
        token = self.headers.get("X-Clawd-Token") or self.q("token") or ""
        if hmac.compare_digest(token.encode(), str(self.server.cfg["token"]).encode()):
            self.server.failures.pop(ip, None)
            return True
        fails.append(now)
        self.server.failures[ip] = fails
        self.close_connection = True
        self.send_json({"error": "Jeton invalide"}, 401)
        return False

    def _static(self, path):
        rel = "index.html" if path == "/" else path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        if WEB_DIR.resolve() not in target.parents or not target.is_file():
            raise ClawdError("Page introuvable", 404)
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        self.send_bytes(target.read_bytes(), ctype, {"X-Content-Type-Options": "nosniff",
                                                     "X-Frame-Options": "DENY",
                                                     "Referrer-Policy": "no-referrer"})


def _error_info(exc):
    if isinstance(exc, ClawdError):
        return exc.status, str(exc)
    if isinstance(exc, FileNotFoundError):
        return 404, "Introuvable"
    if isinstance(exc, PermissionError):
        return 403, "Accès refusé (fichier protégé ou droits insuffisants)"
    if isinstance(exc, FileExistsError):
        return 409, "Existe déjà"
    if isinstance(exc, (NotADirectoryError, IsADirectoryError, ValueError, KeyError, TypeError)):
        return 400, f"Requête invalide : {exc}"
    if isinstance(exc, OSError):
        return 400, exc.strerror or str(exc)
    return 500, f"Erreur interne : {exc}"


# ====================================================================== routes : général


@route("GET", "/api/ping")
def api_ping(h):
    h.send_json({"app": "clawd", "version": VERSION, "name": h.server.cfg["name"]})


@route("GET", "/api/system")
def api_system(h):
    h.send_json(sysinfo.system_info(h.server.sampler, h.server.cfg))


@route("GET", "/api/activity")
def api_activity(h):
    h.send_json({"activity": list(h.server.activity)[::-1]})


@route("POST", "/api/token")
def api_token(h):
    """Change le jeton d'accès (l'interface devra se reconnecter)."""
    import secrets

    data = h.body_json()
    new = (data.get("token") or "").strip() or secrets.token_urlsafe(24)
    if len(new) < 8:
        raise ClawdError("Le jeton doit faire au moins 8 caractères", 400)
    h.server.cfg["token"] = new
    save_config(h.server.cfg)
    h.audit("Jeton changé")
    h.send_json({"token": new})


# ====================================================================== routes : fichiers


@route("GET", "/api/fs/list")
def api_fs_list(h):
    h.send_json(files.list_dir(h.q("path", "")))


@route("GET", "/api/fs/places")
def api_fs_places(h):
    h.send_json({"places": files.places(), "home": os.path.expanduser("~"), "windows": IS_WINDOWS})


@route("GET", "/api/fs/read")
def api_fs_read(h):
    h.send_json(files.read_text(h.q("path")))


@route("GET", "/api/fs/search")
def api_fs_search(h):
    h.audit("Recherche", f"« {h.q('q')} » dans {h.q('path')}")
    h.send_json(files.search(h.q("path", ""), h.q("q", ""), limit=int(h.q("limit", 300))))


@route("GET", "/api/fs/download")
def api_fs_download(h):
    path = files.norm(h.q("path"))
    if not os.path.isfile(path):
        raise ClawdError("Fichier introuvable", 404)
    size = os.path.getsize(path)
    name = os.path.basename(path)
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    inline = h.q("inline") == "1"
    if inline and not ctype.startswith(("image/", "video/", "audio/")) and ctype != "application/pdf":
        ctype = "text/plain; charset=utf-8"  # jamais de HTML/JS exécuté dans le navigateur
    disp = "inline" if inline else "attachment"
    ascii_name = name.encode("ascii", "replace").decode().replace('"', "_")
    if not inline:
        h.audit("Téléchargement", path)
    h.send_response(200)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(size))
    h.send_header("Content-Disposition", f"{disp}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}")
    h.send_header("X-Content-Type-Options", "nosniff")
    if ctype != "application/pdf":  # le lecteur PDF du navigateur refuse les pages « sandbox »
        h.send_header("Content-Security-Policy", "sandbox")
    h.end_headers()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            h.wfile.write(chunk)


@route("POST", "/api/fs/upload", perm="allow_write")
def api_fs_upload(h):
    target = files.upload_target(h.q("dir"), h.q("name"))
    remaining = int(h.headers.get("Content-Length") or 0)
    tmp = target + ".clawdpart"
    try:
        with open(tmp, "wb") as fh:
            while remaining > 0:
                chunk = h.rfile.read(min(CHUNK, remaining))
                if not chunk:
                    raise ClawdError("Envoi interrompu", 400)
                fh.write(chunk)
                remaining -= len(chunk)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    h.audit("Envoi de fichier", target)
    h.send_json({"path": target})


@route("POST", "/api/fs/mkdir", perm="allow_write")
def api_fs_mkdir(h):
    d = h.body_json()
    target = files.make_dir(d.get("path"), d.get("name"))
    h.audit("Nouveau dossier", target)
    h.send_json({"path": target})


@route("POST", "/api/fs/rename", perm="allow_write")
def api_fs_rename(h):
    d = h.body_json()
    target = files.rename(d.get("path"), d.get("name"))
    h.audit("Renommage", f"{d.get('path')} → {target}")
    h.send_json({"path": target})


@route("POST", "/api/fs/delete", perm="allow_write")
def api_fs_delete(h):
    d = h.body_json()
    files.delete(d.get("path"))
    h.audit("Suppression", d.get("path"))
    h.send_json({"ok": True})


@route("POST", "/api/fs/write", perm="allow_write")
def api_fs_write(h):
    d = h.body_json()
    files.write_text(d.get("path"), d.get("content", ""))
    h.audit("Fichier modifié", d.get("path"))
    h.send_json({"ok": True})


@route("POST", "/api/fs/open", perm="allow_control")
def api_fs_open(h):
    d = h.body_json()
    files.open_on_pc(d.get("path"))
    h.audit("Ouverture sur le PC", d.get("path"))
    h.send_json({"ok": True})


# ====================================================================== routes : balade


@route("POST", "/api/wander/start")
def api_wander_start(h):
    d = h.body_json()
    depth = d.get("max_depth")
    h.server.wanderer.start(d.get("root"), d.get("mode", "balade"), d.get("speed", 1.5),
                            d.get("max_steps", 200), int(depth) if depth not in (None, "") else None)
    h.audit("Balade lancée", f"{d.get('mode', 'balade')} depuis {h.server.wanderer.root}")
    h.send_json(h.server.wanderer.status())


@route("POST", "/api/wander/stop")
def api_wander_stop(h):
    h.server.wanderer.stop()
    h.audit("Balade arrêtée")
    h.send_json({"ok": True})


@route("GET", "/api/wander/status")
def api_wander_status(h):
    h.send_json(h.server.wanderer.status(float(h.q("since", 0) or 0)))


# ====================================================================== routes : processus & terminal


@route("GET", "/api/processes")
def api_processes(h):
    h.send_json({"processes": sysinfo.list_processes()})


@route("POST", "/api/processes/kill", perm="allow_control")
def api_kill(h):
    d = h.body_json()
    sysinfo.kill_process(d.get("pid"))
    h.audit("Processus arrêté", f"PID {d.get('pid')} {d.get('name', '')}")
    h.send_json({"ok": True})


@route("GET", "/api/shells", perm="allow_exec")
def api_shells(h):
    h.send_json({"shells": control.shells(), "cwd": os.path.expanduser("~")})


@route("POST", "/api/exec", perm="allow_exec")
def api_exec(h):
    d = h.body_json()
    h.audit("Commande", f"[{d.get('shell')}] {d.get('command')}")
    h.send_json(control.run_command(d.get("command"), d.get("shell"), d.get("cwd"), d.get("timeout", 60)))


# ====================================================================== routes : écran & contrôle


@route("GET", "/api/screenshot", perm="allow_control")
def api_screenshot(h):
    data, geo = control.screenshot(h.q("scale", 0.6), h.q("quality", 70))
    h.send_bytes(data, "image/jpeg", {f"X-Screen-{k.title()}": str(v) for k, v in geo.items()})


@route("POST", "/api/input", perm="allow_control")
def api_input(h):
    d = h.body_json()
    action = d.get("action")
    control.send_input(action, d)
    if action in ("type", "keys"):
        h.audit("Clavier", d.get("keys") or f"{len(str(d.get('text', '')))} caractère(s)")
    h.send_json({"ok": True})


@route("POST", "/api/power", perm="allow_control")
def api_power(h):
    d = h.body_json()
    control.power(d.get("action"))
    h.audit("Alimentation", d.get("action"))
    h.send_json({"ok": True})


@route("POST", "/api/message", perm="allow_control")
def api_message(h):
    d = h.body_json()
    control.show_message(d.get("text"))
    h.audit("Message affiché", d.get("text"))
    h.send_json({"ok": True})


# ====================================================================== démarrage


def main(argv=None):
    parser = argparse.ArgumentParser(prog="clawd", description="Clawd — agent PC pilotable via le web")
    parser.add_argument("--host", help="adresse d'écoute (défaut : config.json, 0.0.0.0)")
    parser.add_argument("--port", type=int, help="port d'écoute (défaut : 9090)")
    parser.add_argument("--show-token", action="store_true", help="affiche le jeton et quitte")
    parser.add_argument("--new-token", action="store_true", help="génère un nouveau jeton et quitte")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    cfg = load_config()
    if args.new_token:
        import secrets
        cfg["token"] = secrets.token_urlsafe(24)
        save_config(cfg)
        args.show_token = True
    if args.show_token:
        print(cfg["token"])
        return
    if args.host:
        cfg["host"] = args.host
    if args.port:
        cfg["port"] = args.port

    handlers = [logging.StreamHandler(sys.stdout)] if sys.stdout else []
    try:
        handlers.append(logging.FileHandler(APP_DIR / "clawd.log", encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)

    control.enable_dpi_awareness()
    try:
        server = ClawdServer(cfg)
    except OSError as exc:
        log.error("Impossible d'écouter sur %s:%s — %s (port déjà utilisé ?)", cfg["host"], cfg["port"], exc)
        sys.exit(1)

    port = cfg["port"]
    hosts = ["127.0.0.1"] + (sysinfo.local_ips() if cfg["host"] in ("0.0.0.0", "") else [])
    banner = [
        "",
        "   Clawd v%s est réveillé sur « %s »" % (VERSION, cfg["name"]),
        "",
        "   Interface :",
        *[f"     http://{ip}:{port}/#token={cfg['token']}" for ip in dict.fromkeys(hosts)],
        "",
        f"   Jeton d'accès : {cfg['token']}",
        f"   Configuration : {config_path()}",
        "   (Ctrl+C pour arrêter)",
        "",
    ]
    for line in banner:
        log.info(line)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        log.info("Clawd va se coucher. À bientôt !")
    finally:
        server.wanderer.stop()
        server.server_close()
