"""Informations système : CPU, mémoire, disques, batterie, processus.

Utilise psutil s'il est installé, sinon l'API Windows (ctypes) ou /proc sous Linux.
"""
import ctypes
import datetime
import getpass
import os
import platform
import shutil
import signal
import socket
import subprocess
import threading
import time
from collections import deque

from . import IS_WINDOWS, ClawdError

try:
    import psutil  # optionnel
except ImportError:  # pragma: no cover
    psutil = None

CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

if IS_WINDOWS:
    from ctypes import wintypes

    _k32 = ctypes.windll.kernel32

    class FILETIME(ctypes.Structure):
        _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    class SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", ctypes.c_ubyte),
            ("BatteryFlag", ctypes.c_ubyte),
            ("BatteryLifePercent", ctypes.c_ubyte),
            ("SystemStatusFlag", ctypes.c_ubyte),
            ("BatteryLifeTime", wintypes.DWORD),
            ("BatteryFullLifeTime", wintypes.DWORD),
        ]

    _k32.GetTickCount64.restype = ctypes.c_ulonglong

    def _ft(ft):
        return (ft.hi << 32) | ft.lo


# --------------------------------------------------------------------------- CPU


def _cpu_times():
    """Temps CPU cumulés (idle, total) ou None."""
    if IS_WINDOWS:
        idle, kern, user = FILETIME(), FILETIME(), FILETIME()
        if not _k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
            return None
        return _ft(idle), _ft(kern) + _ft(user)  # le temps noyau inclut l'idle
    try:
        with open("/proc/stat", encoding="ascii") as fh:
            vals = [int(v) for v in fh.readline().split()[1:]]
        return vals[3] + (vals[4] if len(vals) > 4 else 0), sum(vals)
    except (OSError, ValueError, IndexError):
        return None


class Sampler:
    """Échantillonne CPU et RAM toutes les secondes (historique pour les graphiques)."""

    def __init__(self, size=90):
        self.cpu = deque(maxlen=size)
        self.ram = deque(maxlen=size)
        self._prev = None
        self._lock = threading.Lock()
        threading.Thread(target=self._loop, name="clawd-sampler", daemon=True).start()

    def _cpu_now(self):
        if psutil:
            return psutil.cpu_percent(interval=None)
        cur = _cpu_times()
        if cur is None:
            return None
        prev, self._prev = self._prev, cur
        if prev is None:
            return None
        d_idle, d_total = cur[0] - prev[0], cur[1] - prev[1]
        if d_total <= 0:
            return 0.0
        return max(0.0, min(100.0, 100.0 * (1 - d_idle / d_total)))

    def _loop(self):
        while True:
            try:
                cpu = self._cpu_now()
                mem = memory()
                with self._lock:
                    if cpu is not None:
                        self.cpu.append(round(cpu, 1))
                    if mem:
                        self.ram.append(mem["percent"])
            except Exception:  # ne jamais tuer le thread
                pass
            time.sleep(1)

    def snapshot(self):
        with self._lock:
            return list(self.cpu), list(self.ram)


# --------------------------------------------------------------------------- mémoire / uptime / batterie


def memory():
    if psutil:
        vm = psutil.virtual_memory()
        return {"total": vm.total, "available": vm.available, "used": vm.total - vm.available,
                "percent": round(vm.percent, 1)}
    if IS_WINDOWS:
        ms = MEMORYSTATUSEX()
        ms.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not _k32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            return None
        total, avail = ms.ullTotalPhys, ms.ullAvailPhys
    else:
        info = {}
        try:
            with open("/proc/meminfo", encoding="ascii") as fh:
                for line in fh:
                    key, val = line.split(":", 1)
                    info[key] = int(val.split()[0]) * 1024
        except (OSError, ValueError):
            return None
        total = info.get("MemTotal", 0)
        avail = info.get("MemAvailable", info.get("MemFree", 0))
    if not total:
        return None
    return {"total": total, "available": avail, "used": total - avail,
            "percent": round(100.0 * (total - avail) / total, 1)}


def uptime_seconds():
    if psutil:
        return int(time.time() - psutil.boot_time())
    if IS_WINDOWS:
        return int(_k32.GetTickCount64() // 1000)
    try:
        with open("/proc/uptime", encoding="ascii") as fh:
            return int(float(fh.read().split()[0]))
    except (OSError, ValueError):
        return None


def battery():
    if psutil and hasattr(psutil, "sensors_battery"):
        try:
            b = psutil.sensors_battery()
        except Exception:
            b = None
        if b is None:
            return None
        return {"percent": round(b.percent), "plugged": bool(b.power_plugged)}
    if IS_WINDOWS:
        st = SYSTEM_POWER_STATUS()
        if not _k32.GetSystemPowerStatus(ctypes.byref(st)) or st.BatteryFlag & 128 or st.BatteryLifePercent == 255:
            return None
        return {"percent": st.BatteryLifePercent, "plugged": st.ACLineStatus == 1}
    return None


# --------------------------------------------------------------------------- disques / réseau


def list_drives():
    if IS_WINDOWS:
        mask = _k32.GetLogicalDrives()
        return [f"{chr(65 + i)}:\\" for i in range(26) if mask >> i & 1]
    return ["/"]


_DRIVE_TYPES = {2: "Amovible", 3: "Disque local", 4: "Réseau", 5: "CD/DVD", 6: "RAM disque"}


def drive_info(root):
    info = {"path": root, "label": root, "type": "Disque", "total": None, "free": None, "used": None}
    if IS_WINDOWS:
        info["type"] = _DRIVE_TYPES.get(_k32.GetDriveTypeW(root), "Disque")
        buf = ctypes.create_unicode_buffer(261)
        old_mode = _k32.SetErrorMode(1)  # pas de popup « insérer un disque »
        try:
            if _k32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0) and buf.value:
                info["label"] = f"{buf.value} ({root.rstrip(chr(92))})"
        finally:
            _k32.SetErrorMode(old_mode)
    try:
        du = shutil.disk_usage(root)
        info.update(total=du.total, free=du.free, used=du.used)
    except OSError:
        pass
    return info


def local_ips():
    ips = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # aucun paquet envoyé
            ips.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except OSError:
        pass
    return ips or ["127.0.0.1"]


def system_info(sampler, cfg):
    cpu_hist, ram_hist = sampler.snapshot()
    try:
        user = getpass.getuser()
    except Exception:
        user = "?"
    os_name = f"{platform.system()} {platform.release()}"
    if IS_WINDOWS:
        os_name = f"Windows {platform.release()} ({platform.version()})"
    return {
        "name": cfg["name"],
        "hostname": socket.gethostname(),
        "user": user,
        "os": os_name,
        "arch": platform.machine(),
        "cpu_model": platform.processor() or platform.machine(),
        "cpu_count": os.cpu_count(),
        "cpu_percent": cpu_hist[-1] if cpu_hist else None,
        "cpu_history": cpu_hist,
        "ram_history": ram_hist,
        "memory": memory(),
        "uptime": uptime_seconds(),
        "battery": battery(),
        "disks": [drive_info(d) for d in list_drives()],
        "ips": local_ips(),
        "port": cfg["port"],
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "psutil": psutil is not None,
        "permissions": {k: cfg[k] for k in ("allow_exec", "allow_write", "allow_control")},
    }


# --------------------------------------------------------------------------- processus


def _digits(text):
    d = "".join(ch for ch in text if ch.isdigit())
    return int(d) if d else 0


def list_processes():
    procs = []
    if psutil:
        for p in psutil.process_iter(["pid", "name", "username", "memory_info", "cpu_percent"]):
            info = p.info
            mem = info.get("memory_info")
            procs.append({
                "pid": info["pid"],
                "name": info.get("name") or "?",
                "user": (info.get("username") or "").split("\\")[-1],
                "memory": mem.rss if mem else 0,
                "cpu": round(info.get("cpu_percent") or 0.0, 1),
            })
        return procs
    if IS_WINDOWS:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                             creationflags=CREATE_NO_WINDOW, timeout=20)
        text = out.stdout.decode("oem", errors="replace")
        import csv
        for row in csv.reader(text.splitlines()):
            if len(row) >= 5:
                procs.append({"pid": _digits(row[1]), "name": row[0], "user": row[2],
                              "memory": _digits(row[4]) * 1024, "cpu": None})
        return procs
    out = subprocess.run(["ps", "-eo", "pid=,user=,rss=,pcpu=,comm="], capture_output=True, text=True, timeout=20)
    for line in out.stdout.splitlines():
        parts = line.split(None, 4)
        if len(parts) == 5:
            procs.append({"pid": int(parts[0]), "user": parts[1], "memory": int(parts[2]) * 1024,
                          "cpu": float(parts[3]), "name": parts[4]})
    return procs


def kill_process(pid):
    pid = int(pid)
    if pid in (0, 4, os.getpid()):
        raise ClawdError("Je ne vais pas me tuer moi-même (ni le système) !", 400)
    if psutil:
        try:
            psutil.Process(pid).kill()
        except psutil.NoSuchProcess:
            raise ClawdError("Processus introuvable", 404)
        except psutil.AccessDenied:
            raise ClawdError("Accès refusé (droits administrateur nécessaires ?)", 403)
        return
    if IS_WINDOWS:
        out = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                             creationflags=CREATE_NO_WINDOW, timeout=20)
        if out.returncode != 0:
            raise ClawdError(out.stderr.decode("oem", errors="replace").strip() or "Échec", 400)
        return
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        raise ClawdError("Processus introuvable", 404)
