"""One original-color vector asset for the application and window chrome."""
import sys
from pathlib import Path
from modules.config_manager import BASE_DIR

ICON_RELATIVE_PATH = Path("images/security-protection-protect-key-password-login_108554.svg")
ICON_PATH = BASE_DIR / ICON_RELATIVE_PATH
if not ICON_PATH.is_file() and getattr(sys, "frozen", False):
    ICON_PATH = Path(sys._MEIPASS) / ICON_RELATIVE_PATH


def application_icon():
    from PySide6.QtGui import QIcon

    if not ICON_PATH.is_file():
        raise FileNotFoundError(ICON_PATH)
    return QIcon(str(ICON_PATH))
