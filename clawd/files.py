"""Explorateur de fichiers : lister, lire, rechercher, créer, renommer, supprimer."""
import os
import shutil
import stat
import sys
import time
from collections import deque
from pathlib import Path

from . import IS_WINDOWS, ClawdError
from .sysinfo import drive_info, list_drives

FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
TEXT_PREVIEW_MAX = 512 * 1024


def norm(path):
    """Chemin absolu normalisé ; '' = racine virtuelle « Ce PC »."""
    path = (path or "").strip().strip('"')
    if not path:
        return ""
    path = os.path.expandvars(os.path.expanduser(path))
    if IS_WINDOWS and len(path) == 2 and path[1] == ":":
        path += "\\"
    return os.path.abspath(path)


def is_reparse(entry):
    """Vrai pour les liens symboliques et jonctions (évite les boucles infinies)."""
    try:
        if entry.is_symlink():
            return True
        if hasattr(entry, "is_junction") and entry.is_junction():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True


def _is_hidden(name, st):
    attrs = getattr(st, "st_file_attributes", 0)
    return name.startswith(".") or bool(attrs & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))


def entry_dict(entry):
    try:
        st = entry.stat(follow_symlinks=False)
        is_dir = entry.is_dir()
    except OSError:
        return {"name": entry.name, "path": entry.path, "is_dir": False, "size": None,
                "mtime": None, "hidden": False, "error": True}
    return {
        "name": entry.name,
        "path": entry.path,
        "is_dir": is_dir,
        "size": None if is_dir else st.st_size,
        "mtime": int(st.st_mtime),
        "hidden": _is_hidden(entry.name, st),
        "link": is_reparse(entry),
    }


def parent_of(path):
    if not path:
        return None
    parent = os.path.dirname(path)
    if parent == path:  # racine d'un lecteur
        return "" if IS_WINDOWS else None
    return parent


def crumbs(path):
    out = [{"name": "Ce PC", "path": ""}] if IS_WINDOWS else []
    if not path:
        return out
    p = Path(path)
    for part in reversed([p, *p.parents]):
        name = part.name or str(part).rstrip("\\") or "/"
        out.append({"name": name, "path": str(part)})
    return out


def places():
    home = Path.home()
    candidates = [
        ("Accueil", home),
        ("Bureau", home / "Desktop"), ("Bureau", home / "OneDrive" / "Desktop"), ("Bureau", home / "OneDrive" / "Bureau"),
        ("Documents", home / "Documents"), ("Documents", home / "OneDrive" / "Documents"),
        ("Téléchargements", home / "Downloads"),
        ("Images", home / "Pictures"), ("Images", home / "OneDrive" / "Images"), ("Images", home / "OneDrive" / "Pictures"),
        ("Musique", home / "Music"),
        ("Vidéos", home / "Videos"),
        ("Temp", Path(os.environ.get("TEMP", "/tmp"))),
    ]
    seen, out = set(), []
    for label, path in candidates:
        if label in seen or not path.is_dir():
            continue
        seen.add(label)
        out.append({"name": label, "path": str(path)})
    return out


def list_dir(path):
    path = norm(path)
    if not path:
        entries = []
        for d in list_drives():
            info = drive_info(d)
            entries.append({"name": info["label"], "path": d, "is_dir": True, "size": None, "mtime": None,
                            "hidden": False, "drive": info})
        return {"path": "", "parent": None, "crumbs": crumbs(""), "entries": entries}
    if not os.path.isdir(path):
        raise ClawdError("Ce dossier n'existe pas", 404)
    with os.scandir(path) as it:
        entries = [entry_dict(e) for e in it]
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].casefold()))
    return {"path": path, "parent": parent_of(path), "crumbs": crumbs(path), "entries": entries}


def read_text(path):
    path = norm(path)
    if not os.path.isfile(path):
        raise ClawdError("Fichier introuvable", 404)
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        data = fh.read(TEXT_PREVIEW_MAX)
    if b"\x00" in data[:8192]:
        raise ClawdError("Fichier binaire : aperçu impossible, télécharge-le plutôt.", 415)
    for enc in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover
        text = data.decode("latin-1", errors="replace")
        enc = "latin-1"
    return {"path": path, "size": size, "truncated": size > TEXT_PREVIEW_MAX, "encoding": enc, "content": text}


def write_text(path, content):
    path = norm(path)
    if os.path.isdir(path):
        raise ClawdError("C'est un dossier", 400)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(content)


def _check_name(name):
    name = (name or "").strip()
    bad = set('<>:"/\\|?*') if IS_WINDOWS else {"/"}
    if not name or name in (".", "..") or any(c in bad for c in name):
        raise ClawdError("Nom invalide", 400)
    return name


def make_dir(parent, name):
    target = os.path.join(norm(parent), _check_name(name))
    os.makedirs(target, exist_ok=False)
    return target


def rename(path, new_name):
    path = norm(path)
    if not os.path.lexists(path):
        raise ClawdError("Introuvable", 404)
    target = os.path.join(os.path.dirname(path), _check_name(new_name))
    if os.path.lexists(target):
        raise ClawdError("Un élément porte déjà ce nom", 409)
    os.rename(path, target)
    return target


def _force_writable(func, path, _exc):
    os.chmod(path, stat.S_IWRITE)
    func(path)


def delete(path):
    path = norm(path)
    if not path or parent_of(path) in (None, ""):
        raise ClawdError("Je refuse de supprimer la racine d'un lecteur.", 400)
    if os.path.isdir(path) and not os.path.islink(path):
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_force_writable)
        else:
            shutil.rmtree(path, onerror=_force_writable)
    else:
        os.remove(path)


def upload_target(directory, name):
    directory = norm(directory)
    if not os.path.isdir(directory):
        raise ClawdError("Dossier de destination introuvable", 404)
    name = _check_name(os.path.basename(name or ""))
    target = os.path.join(directory, name)
    base, ext = os.path.splitext(name)
    i = 1
    while os.path.exists(target):
        target = os.path.join(directory, f"{base} ({i}){ext}")
        i += 1
    return target


def open_on_pc(path):
    path = norm(path)
    if not os.path.exists(path):
        raise ClawdError("Introuvable", 404)
    if IS_WINDOWS:
        os.startfile(path)  # noqa: S606 — ouvre avec l'application par défaut
    else:
        raise ClawdError("Disponible uniquement sous Windows", 501)


def walk(root, max_depth=None, stop=None):
    """Parcours en largeur sans suivre les liens ; produit (dossier, [entrées])."""
    queue = deque([(root, 0)])
    while queue:
        if stop and stop():
            return
        current, depth = queue.popleft()
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except OSError:
            continue
        yield current, entries
        if max_depth is not None and depth >= max_depth:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False) and not is_reparse(e):
                    queue.append((e.path, depth + 1))
            except OSError:
                pass


def search(root, query, limit=200, timeout=15.0):
    root = norm(root) or (list_drives()[0])
    q = (query or "").strip().casefold()
    if not q:
        raise ClawdError("Que cherches-tu ?", 400)
    deadline = time.monotonic() + timeout
    results, scanned = [], 0
    for _folder, entries in walk(root, stop=lambda: time.monotonic() > deadline):
        for e in entries:
            scanned += 1
            if q in e.name.casefold():
                results.append(entry_dict(e))
                if len(results) >= limit:
                    return {"results": results, "complete": False, "scanned": scanned}
    return {"results": results, "complete": time.monotonic() <= deadline, "scanned": scanned}
