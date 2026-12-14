"""La balade de Clawd : il se promène dans les dossiers du PC et raconte ce qu'il voit.

Deux modes :
  * « balade »      — marche aléatoire, un dossier à la fois, à vitesse réglable ;
  * « exploration » — parcours complet d'une arborescence avec statistiques.
"""
import heapq
import os
import random
import threading
import time
from collections import Counter, deque
from pathlib import Path

from . import ClawdError
from .files import is_reparse, norm, walk

CATEGORIES = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".svg", ".ico", ".tif", ".tiff", ".raw"},
    "Vidéos": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v"},
    "Musique": {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".wma"},
    "Documents": {".pdf", ".doc", ".docx", ".odt", ".txt", ".rtf", ".md", ".xls", ".xlsx", ".ods", ".csv",
                  ".ppt", ".pptx", ".odp"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".iso", ".cab", ".bz2", ".xz"},
    "Programmes": {".exe", ".msi", ".dll", ".bat", ".cmd", ".ps1", ".sys", ".appx", ".msix"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".xml", ".java", ".c", ".cpp", ".h", ".cs", ".go",
             ".rs", ".php", ".rb", ".sh", ".yml", ".yaml", ".ini", ".cfg", ".toml"},
}
EXT_TO_CAT = {ext: cat for cat, exts in CATEGORIES.items() for ext in exts}

REMARKS = [
    "Hmm, intéressant…", "Je renifle un peu partout.", "C'est calme ici.", "Ça sent la poussière numérique.",
    "Je note tout dans mon carnet.", "Oh, du rangement à faire !", "Je trottine vers la suite.",
]


def category(name):
    return EXT_TO_CAT.get(os.path.splitext(name)[1].lower(), "Autres")


class Wanderer:
    def __init__(self):
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._reset(None, "balade")

    # ------------------------------------------------------------------ état

    def _reset(self, root, mode):
        self.root = root
        self.mode = mode
        self.current = root
        self.running = False
        self.started = None
        self.finished = None
        self.steps = 0
        self.dirs = 0
        self.files = 0
        self.bytes = 0
        self.errors = 0
        self.categories = Counter()
        self.category_bytes = Counter()
        self.extensions = Counter()
        self.largest = []   # tas min (taille, chemin)
        self.recent = []    # tas min (mtime, chemin)
        self.journal = deque(maxlen=400)
        self.visited = set()

    def _log(self, kind, text, path=None):
        with self._lock:
            self.journal.append({"t": time.time(), "kind": kind, "text": text, "path": path})

    def _keep_top(self, heap, item, n=15):
        if len(heap) < n:
            heapq.heappush(heap, item)
        elif item > heap[0]:
            heapq.heapreplace(heap, item)

    def _observe(self, folder, entries):
        """Analyse un dossier et met à jour les statistiques. Renvoie (sous-dossiers, nb fichiers, taille, plus gros)."""
        subdirs, files = [], []
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if not is_reparse(e):
                        subdirs.append(e.path)
                    continue
                files.append((e.name, e.path, e.stat(follow_symlinks=False)))
            except OSError:
                continue
        size, biggest = 0, None
        with self._lock:
            for name, path, st in files:
                size += st.st_size
                cat = category(name)
                self.categories[cat] += 1
                self.category_bytes[cat] += st.st_size
                self.extensions[os.path.splitext(name)[1].lower() or "(sans)"] += 1
                self._keep_top(self.largest, (st.st_size, path))
                self._keep_top(self.recent, (st.st_mtime, path))
                if biggest is None or st.st_size > biggest[0]:
                    biggest = (st.st_size, name)
            self.dirs += 1
            self.files += len(files)
            self.bytes += size
            self.current = folder
        return subdirs, len(files), size, biggest

    # ------------------------------------------------------------------ contrôle

    def start(self, root, mode="balade", speed=1.5, max_steps=200, max_depth=None):
        if self.running:
            raise ClawdError("Je suis déjà en balade ! Arrête-moi d'abord.", 409)
        root = norm(root) or str(Path.home())
        if not os.path.isdir(root):
            raise ClawdError("Point de départ introuvable", 404)
        if mode not in ("balade", "exploration"):
            raise ClawdError("Mode inconnu", 400)
        self._stop.clear()
        with self._lock:
            self._reset(root, mode)
            self.running = True
            self.started = time.time()
        speed = max(0.0, min(float(speed), 30.0))
        max_steps = max(1, min(int(max_steps), 100000))
        target = self._random_walk if mode == "balade" else self._explore
        args = (root, speed, max_steps) if mode == "balade" else (root, max_steps, max_depth)
        self._thread = threading.Thread(target=self._run, args=(target, args), name="clawd-wander", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self, target, args):
        try:
            target(*args)
        except Exception as exc:  # pragma: no cover
            self._log("error", f"Aïe, je me suis pris les pattes : {exc}")
        finally:
            with self._lock:
                self.running = False
                self.finished = time.time()
            self._log("end", "Fin de la promenade. " + self._summary())

    def _summary(self):
        return f"{self.dirs} dossiers visités, {self.files} fichiers vus ({_human(self.bytes)})."

    # ------------------------------------------------------------------ modes

    def _random_walk(self, root, speed, max_steps):
        self._log("start", f"Je pars me balader depuis {root} !", root)
        current, trail = root, []
        while self.steps < max_steps and not self._stop.is_set():
            self.steps += 1
            try:
                with os.scandir(current) as it:
                    entries = list(it)
            except OSError as exc:
                self.errors += 1
                self._log("blocked", f"Porte fermée : {current} ({exc.strerror or exc})", current)
                current = trail.pop() if trail else root
                continue
            new = current not in self.visited
            self.visited.add(current)
            if new:
                subdirs, nfiles, size, biggest = self._observe(current, entries)
            else:
                subdirs = [e.path for e in entries if _safe_isdir(e)]
                nfiles, size, biggest = None, 0, None
                with self._lock:
                    self.current = current
            name = os.path.basename(current.rstrip("\\/")) or current
            if new:
                msg = f"J'entre dans « {name} » : {len(subdirs)} dossier(s), {nfiles} fichier(s)"
                if biggest:
                    msg += f", le plus gros est {biggest[1]} ({_human(biggest[0])})"
                self._log("visit", msg + ". " + random.choice(REMARKS), current)
            else:
                self._log("visit", f"Je repasse par « {name} ».", current)

            unexplored = [d for d in subdirs if d not in self.visited]
            choices = unexplored or subdirs
            go_up = (not choices) or (trail and random.random() < (0.15 if unexplored else 0.5))
            if go_up:
                if not trail:
                    self._log("info", "Plus aucun chemin à explorer par ici.", current)
                    break
                current = trail.pop()
            else:
                trail.append(current)
                current = random.choice(choices)
            if self._stop.wait(speed):
                break

    def _explore(self, root, max_dirs, max_depth):
        self._log("start", f"Exploration complète de {root} (max {max_dirs} dossiers).", root)
        last_log = 0.0
        for folder, entries in walk(root, max_depth=max_depth, stop=self._stop.is_set):
            self.steps += 1
            _sub, nfiles, size, _big = self._observe(folder, entries)
            now = time.monotonic()
            if now - last_log > 0.5:
                last_log = now
                self._log("visit", f"{folder} — {nfiles} fichier(s), {_human(size)}", folder)
            if self.dirs >= max_dirs:
                self._log("info", "Limite de dossiers atteinte, je m'arrête là.")
                break

    # ------------------------------------------------------------------ lecture

    def status(self, since=0.0):
        with self._lock:
            return {
                "running": self.running,
                "mode": self.mode,
                "root": self.root,
                "current": self.current,
                "started": self.started,
                "finished": self.finished,
                "steps": self.steps,
                "dirs": self.dirs,
                "files": self.files,
                "bytes": self.bytes,
                "errors": self.errors,
                "categories": [{"name": k, "count": v, "bytes": self.category_bytes[k]}
                               for k, v in self.categories.most_common()],
                "extensions": self.extensions.most_common(12),
                "largest": [{"size": s, "path": p} for s, p in sorted(self.largest, reverse=True)],
                "recent": [{"mtime": int(m), "path": p} for m, p in sorted(self.recent, reverse=True)],
                "journal": [j for j in self.journal if j["t"] > since],
            }


def _safe_isdir(entry):
    try:
        return entry.is_dir(follow_symlinks=False) and not is_reparse(entry)
    except OSError:
        return False


def _human(n):
    n = float(n or 0)
    for unit in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024 or unit == "To":
            return f"{n:.0f} {unit}" if unit == "o" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} o"  # pragma: no cover
