"""Clawd — agent PC Windows qui se balade sur la machine et se pilote via une interface web."""
import os
import sys
from pathlib import Path

VERSION = "1.0.0"
IS_WINDOWS = os.name == "nt"

# Dossier des fichiers statiques (compatible PyInstaller).
if getattr(sys, "frozen", False):
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    APP_DIR = Path(sys.executable).resolve().parent
else:
    BUNDLE_DIR = Path(__file__).resolve().parent.parent
    APP_DIR = BUNDLE_DIR

WEB_DIR = BUNDLE_DIR / "web"


class ClawdError(Exception):
    """Erreur renvoyée proprement à l'interface (message + code HTTP)."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status
