"""Contrôle du PC : terminal, capture d'écran, souris/clavier, alimentation, messages."""
import base64
import html
import io
import os
import re
import subprocess
import tempfile
import threading
import time

from . import IS_WINDOWS, ClawdError
from .files import norm
from .sysinfo import CREATE_NO_WINDOW

try:
    from PIL import Image, ImageGrab  # optionnel : captures plus rapides
except ImportError:  # pragma: no cover
    Image = ImageGrab = None

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32


def enable_dpi_awareness():
    """Coordonnées en pixels physiques (captures et clics alignés sur écrans HiDPI)."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            _user32.SetProcessDPIAware()
        except Exception:
            pass


# --------------------------------------------------------------------------- terminal

_CD_RE = re.compile(r"^\s*(?:cd|chdir|Set-Location|sl)(?:\s+/d)?(?:\s+(.*))?$", re.IGNORECASE)


def shells():
    return ["powershell", "cmd"] if IS_WINDOWS else ["sh"]


def run_command(command, shell=None, cwd=None, timeout=60):
    command = (command or "").strip()
    if not command:
        raise ClawdError("Commande vide", 400)
    cwd = norm(cwd) or os.path.expanduser("~")
    if not os.path.isdir(cwd):
        cwd = os.path.expanduser("~")
    timeout = max(1, min(int(timeout or 60), 600))

    # « cd » est géré ici pour que le dossier courant persiste entre deux commandes.
    m = _CD_RE.match(command)
    if m and "&" not in command and ";" not in command and "|" not in command:
        arg = (m.group(1) or "").strip().strip('"').strip("'")
        if not arg:
            return {"stdout": cwd + "\n", "stderr": "", "code": 0, "cwd": cwd, "duration": 0}
        target = norm(os.path.join(cwd, os.path.expandvars(os.path.expanduser(arg))))
        if not os.path.isdir(target):
            return {"stdout": "", "stderr": f"Dossier introuvable : {arg}\n", "code": 1, "cwd": cwd, "duration": 0}
        return {"stdout": "", "stderr": "", "code": 0, "cwd": target, "duration": 0}

    shell = shell or shells()[0]
    if shell == "powershell":
        args = ps_args("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'\n"
                       + command)
    elif shell == "cmd":
        args = f'cmd /d /s /c "chcp 65001 >nul & {command}"'
    elif shell == "sh" and not IS_WINDOWS:
        args = ["/bin/sh", "-c", command]
    else:
        raise ClawdError("Shell inconnu", 400)

    start = time.monotonic()
    try:
        proc = subprocess.run(args, cwd=cwd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              creationflags=CREATE_NO_WINDOW)
        code = proc.returncode
        out, err = proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        out, err = exc.stdout or b"", (exc.stderr or b"") + f"\n[clawd] délai dépassé ({timeout} s)\n".encode()
        code = -1
    except FileNotFoundError as exc:
        raise ClawdError(f"Shell introuvable : {exc}", 500)
    limit = 2 * 1024 * 1024
    return {
        "stdout": _decode(out[-limit:]),
        "stderr": _clean_clixml(_decode(err[-limit:])),
        "code": code,
        "cwd": cwd,
        "duration": round(time.monotonic() - start, 2),
    }


def ps_args(script):
    """Arguments PowerShell avec le script encodé (aucun souci de guillemets)."""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-EncodedCommand", encoded]


def _clean_clixml(text):
    """PowerShell renvoie parfois ses erreurs au format CLIXML : on garde le texte lisible."""
    if not text.startswith("#< CLIXML"):
        return text
    parts = re.findall(r'<S S="(?:Error|Warning)">(.*?)</S>', text, re.S)
    out = "".join(parts).replace("_x000D__x000A_", "\n").replace("_x000A_", "\n")
    return html.unescape(out) or text


def _decode(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("oem" if IS_WINDOWS else "latin-1", errors="replace")


# --------------------------------------------------------------------------- capture d'écran

_PS_SCREENSHOT = r"""
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
Add-Type -TypeDefinition 'using System;using System.Runtime.InteropServices;public class ClawdDpi{[DllImport("user32.dll")]public static extern bool SetProcessDPIAware();}'
[ClawdDpi]::SetProcessDPIAware() | Out-Null
$b = [System.Windows.Forms.SystemInformation]::VirtualScreen
$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
$w = [int]([Math]::Max(1, $b.Width * __SCALE__)); $h = [int]([Math]::Max(1, $b.Height * __SCALE__))
$out = New-Object System.Drawing.Bitmap $bmp, $w, $h
$out.Save('__PATH__', [System.Drawing.Imaging.ImageFormat]::Jpeg)
Write-Output "$($b.Left) $($b.Top) $($b.Width) $($b.Height)"
"""

_shot_lock = threading.Lock()


def screenshot(scale=0.6, quality=70):
    """Renvoie (jpeg_bytes, {left, top, width, height}) de tout le bureau virtuel."""
    scale = max(0.1, min(float(scale or 0.6), 1.0))
    quality = max(20, min(int(quality or 70), 95))
    with _shot_lock:
        if ImageGrab is not None:
            try:
                img = ImageGrab.grab(all_screens=True) if IS_WINDOWS else ImageGrab.grab()
            except Exception as exc:
                if not IS_WINDOWS:
                    raise ClawdError(f"Capture impossible : {exc}", 501)
                img = None
            if img is not None:
                width, height = img.size
                left = _user32.GetSystemMetrics(76) if IS_WINDOWS else 0
                top = _user32.GetSystemMetrics(77) if IS_WINDOWS else 0
                if scale < 1:
                    img = img.resize((max(1, int(width * scale)), max(1, int(height * scale))), Image.BILINEAR)
                buf = io.BytesIO()
                img.convert("RGB").save(buf, "JPEG", quality=quality)
                return buf.getvalue(), {"left": left, "top": top, "width": width, "height": height}
        if not IS_WINDOWS:
            raise ClawdError("Capture d'écran : installe Pillow (pip install pillow)", 501)
        fd, path = tempfile.mkstemp(suffix=".jpg", prefix="clawd_")
        os.close(fd)
        try:
            script = _PS_SCREENSHOT.replace("__PATH__", path.replace("'", "''")).replace("__SCALE__", f"{scale:.3f}")
            proc = subprocess.run(ps_args(script), capture_output=True, timeout=30,
                                  creationflags=CREATE_NO_WINDOW)
            if proc.returncode != 0 or not os.path.getsize(path):
                raise ClawdError("Capture impossible : " + _clean_clixml(_decode(proc.stderr)).strip()[:300] +
                                 " (Clawd doit tourner dans la session de l'utilisateur, pas en service)", 500)
            left, top, width, height = (int(v) for v in _decode(proc.stdout).split()[-4:])
            with open(path, "rb") as fh:
                return fh.read(), {"left": left, "top": top, "width": width, "height": height}
        finally:
            try:
                os.remove(path)
            except OSError:
                pass


# --------------------------------------------------------------------------- souris / clavier (Windows)

if IS_WINDOWS:
    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
    KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x2, 0x4
    MOUSE_FLAGS = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}
    MOUSEEVENTF_WHEEL = 0x800

VK = {
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "backspace": 0x08, "delete": 0x2E, "space": 0x20,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "win": 0x5B, "ctrl": 0x11, "alt": 0x12, "shift": 0x10,
    "f5": 0x74, "f11": 0x7A, "printscreen": 0x2C, "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD,
    "playpause": 0xB3,
}
for _c in range(ord("a"), ord("z") + 1):
    VK[chr(_c)] = ord(chr(_c).upper())
for _d in range(10):
    VK[str(_d)] = ord(str(_d))


def _send(inputs):
    arr = (INPUT * len(inputs))(*inputs)
    _user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _key(vk, up=False):
    return INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wVk=vk, wScan=0,
                                                                   dwFlags=KEYEVENTF_KEYUP if up else 0)))


def _require_windows():
    if not IS_WINDOWS:
        raise ClawdError("Contrôle souris/clavier disponible uniquement sous Windows", 501)


def send_input(action, data):
    _require_windows()
    if action in ("click", "dblclick", "move"):
        x = int(data["x"]) + _user32.GetSystemMetrics(76)
        y = int(data["y"]) + _user32.GetSystemMetrics(77)
        _user32.SetCursorPos(x, y)
        if action == "move":
            return
        down, up = MOUSE_FLAGS.get(data.get("button", "left"), MOUSE_FLAGS["left"])
        for _ in range(2 if action == "dblclick" else 1):
            _send([INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(dwFlags=down))),
                   INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(dwFlags=up)))])
            time.sleep(0.05)
    elif action == "scroll":
        amount = int(data.get("amount", -3)) * 120
        _send([INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(mouseData=amount & 0xFFFFFFFF,
                                                                   dwFlags=MOUSEEVENTF_WHEEL)))])
    elif action == "type":
        text = str(data.get("text", ""))[:5000]
        for ch in text:
            if ch == "\n":
                _send([_key(VK["enter"]), _key(VK["enter"], up=True)])
                continue
            for unit in _utf16_units(ch):
                _send([INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(wScan=unit, dwFlags=KEYEVENTF_UNICODE))),
                       INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(
                           wScan=unit, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)))])
    elif action == "keys":
        combo = [k.strip().lower() for k in str(data.get("keys", "")).split("+") if k.strip()]
        try:
            codes = [VK[k] for k in combo]
        except KeyError as exc:
            raise ClawdError(f"Touche inconnue : {exc.args[0]}", 400)
        if not codes:
            raise ClawdError("Aucune touche", 400)
        _send([_key(c) for c in codes] + [_key(c, up=True) for c in reversed(codes)])
    else:
        raise ClawdError("Action inconnue", 400)


def _utf16_units(ch):
    b = ch.encode("utf-16-le")
    return [int.from_bytes(b[i:i + 2], "little") for i in range(0, len(b), 2)]


# --------------------------------------------------------------------------- alimentation & messages

POWER = {
    "lock": ["rundll32.exe", "user32.dll,LockWorkStation"],
    "shutdown": ["shutdown", "/s", "/t", "30", "/c", "Clawd : extinction demandée depuis l'interface web"],
    "restart": ["shutdown", "/r", "/t", "30", "/c", "Clawd : redémarrage demandé depuis l'interface web"],
    "logoff": ["shutdown", "/l"],
    "cancel": ["shutdown", "/a"],
    "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
}


def power(action):
    if action not in POWER:
        raise ClawdError("Action inconnue", 400)
    if not IS_WINDOWS:
        raise ClawdError("Disponible uniquement sous Windows", 501)
    proc = subprocess.run(POWER[action], capture_output=True, timeout=20, creationflags=CREATE_NO_WINDOW)
    if proc.returncode != 0 and action != "lock":
        raise ClawdError(_decode(proc.stderr).strip() or _decode(proc.stdout).strip() or "Échec", 400)


def show_message(text, title="Clawd"):
    text = str(text or "").strip()[:2000]
    if not text:
        raise ClawdError("Message vide", 400)
    if not IS_WINDOWS:
        raise ClawdError("Disponible uniquement sous Windows", 501)
    # MB_ICONINFORMATION | MB_SYSTEMMODAL | MB_SETFOREGROUND — dans un thread pour ne pas bloquer.
    threading.Thread(target=_user32.MessageBoxW, args=(None, text, title, 0x40 | 0x1000 | 0x10000),
                     daemon=True).start()
