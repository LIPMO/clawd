"""Chargement / création de la configuration (config.json à côté de l'agent)."""
import json
import os
import secrets
import socket
from pathlib import Path

from . import APP_DIR

DEFAULTS = {
    "name": "",              # nom affiché dans l'interface (défaut : nom du PC)
    "host": "0.0.0.0",       # 0.0.0.0 = accessible depuis le réseau local, 127.0.0.1 = ce PC seulement
    "port": 9090,
    "token": "",             # jeton d'accès (généré au premier lancement)
    "allow_exec": True,      # terminal distant
    "allow_write": True,     # upload / renommer / supprimer / créer des dossiers
    "allow_control": True,   # écran, souris, clavier, verrouillage, extinction
}


def config_path():
    env = os.environ.get("CLAWD_CONFIG")
    return Path(env) if env else APP_DIR / "config.json"


def load_config():
    path = config_path()
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"config.json illisible ({path}) : {exc}")
    cfg = {**DEFAULTS, **data}
    changed = not path.exists() or any(k not in data for k in DEFAULTS)
    if not cfg["token"]:
        cfg["token"] = secrets.token_urlsafe(24)
        changed = True
    if not cfg["name"]:
        cfg["name"] = socket.gethostname()
        changed = True
    if changed:
        save_config(cfg)
    return cfg


def save_config(cfg):
    path = config_path()
    try:
        path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        print(f"[clawd] impossible d'écrire {path} : {exc}")
