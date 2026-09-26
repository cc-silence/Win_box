"""Independent application settings and portable paths."""
import functools
import io
import os
import sys
from configparser import ConfigParser
from pathlib import Path
from modules.config_services.config_store import ConfigPair, user_config_dir

BASE_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
CONFIG_DIR = Path(os.environ.get("CRACKTOOL_CONFIG_DIR", str(BASE_DIR / "config")))
SETTINGS_FILE = CONFIG_DIR / "settings.ini"
THEMES_DIR = BASE_DIR / "themes"
IMAGES_DIR = BASE_DIR / "images"
WORK_DATA_DIR = BASE_DIR / "CrackToolData"
CRACK_WORK_DIR = WORK_DATA_DIR / "crack-work"
APP_DIR_TOKEN = "{APP_DIR}"
USER_DOWNLOADS_TOKEN = "{USER_DOWNLOADS}"
USER_HOME_TOKEN = "{USER_HOME}"
APP_RESOURCE_ROOTS = {"images", "bin", "themes", "config", "CrackToolData"}

def user_downloads_dir():
    # Windows 没有强制规定"下载"目录一定存在；这里优先使用用户目录下的 Downloads。
    # 后续如果需要兼容 OneDrive 或重定向目录，可以在这里集中扩展。
    downloads = Path.home() / "Downloads"
    return downloads

def bool_value(value):
    """把配置文件里的字符串布尔值统一转换为 Python bool。

    ConfigParser 读出来都是字符串，这里统一把常见的"开启"写法转换成布尔值。
    支持：1/0、true/false、yes/no、on/on（不区分大小写）。
    如果传入的已经是 bool 类型，直接返回。
    """
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}

def make_portable_path(value):
    # 保存配置时尽量反向转成可移植路径。
    path = Path(str(value or "").strip()).expanduser()
    if not str(path):
        return ""

    resolved = path.resolve(strict=False)
    base_dir = BASE_DIR.resolve(strict=False)
    downloads_dir = user_downloads_dir().resolve(strict=False)
    home_dir = Path.home().resolve(strict=False)

    app_relative = _relative_to(resolved, base_dir)
    if app_relative is not None:
        return _join_token(APP_DIR_TOKEN, app_relative)

    downloads_relative = _relative_to(resolved, downloads_dir)
    if downloads_relative is not None:
        return _join_token(USER_DOWNLOADS_TOKEN, downloads_relative)

    home_relative = _relative_to(resolved, home_dir)
    if home_relative is not None:
        return _join_token(USER_HOME_TOKEN, home_relative)

    return str(path)

def _relative_to(path, base):
    try:
        return path.relative_to(base)
    except ValueError:
        return None

def _join_token(token, relative_path):
    if str(relative_path) == ".":
        return token
    return token + "\\" + str(relative_path)

def resolve_portable_path(value):
    # 配置文件里允许保存占位符，运行时统一解析成当前电脑上的真实路径。
    # 兼容早期版本误保存的源码目录绝对路径。
    return _cached_resolve_portable_path(str(value or ''))


@functools.lru_cache(maxsize=8192)
def _cached_resolve_portable_path(raw):
    text = raw.strip()
    if not text:
        return Path()
    text = text.replace(APP_DIR_TOKEN, str(BASE_DIR))
    text = text.replace(USER_DOWNLOADS_TOKEN, str(user_downloads_dir()))
    text = text.replace(USER_HOME_TOKEN, str(Path.home()))
    path = Path(text).expanduser()
    return path

class ConfigManager:
    DEFAULT_THEME_LABEL = "default"
    DEFAULTS = {
        "ui": {"theme": "light.qss", "scale": "100", "font": "default", "info_font_delta": "0"},
        "runtime": {"close_button_action": "ask"},
    }

    def __init__(self, path=None):
        # 正常运行时 path 为 None：使用双份存储，主副本在用户级配置目录，
        # 镜像仍是软件目录 config/settings.ini；显式传入路径（测试等）退化为单文件。
        if path is None:
            self.path = SETTINGS_FILE
            self._pair = ConfigPair(user_config_dir() / "settings.ini", SETTINGS_FILE)
        else:
            self.path = Path(path)
            self._pair = None

    def load(self):
        # 先加载默认值，再读取用户配置文件。
        # 这样旧版本配置文件缺少新增字段时，也不会因为 KeyError 导致程序启动失败。
        config = ConfigParser()
        config.read_dict(self.DEFAULTS)
        if self._pair is not None:
            text = self._pair.read_newest_ini_text()
            if text:
                config.read_string(text)
        elif self.path.exists():
            config.read(self.path, encoding="utf-8")
        return config

    def save(self, config):
        # 双份存储：主副本必须成功（沿用原先的报错约定），镜像失败静默降级。
        if self._pair is not None:
            buffer = io.StringIO()
            config.write(buffer)
            self._pair.write_ini_text(buffer.getvalue())
            return
        # 保存前确保 config 目录存在；写入时明确使用 UTF-8，避免 Windows 默认编码导致中文乱码。
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as file:
            config.write(file)

    def has_saved_ui_scale(self):
        """已落盘的用户缩放值就是首启记录；兼容旧版及用户明确保存的 100%。"""
        stored = ConfigParser()
        if self._pair is not None:
            text = self._pair.read_primary_ini_text()
            if text:
                stored.read_string(text)
        elif self.path.is_file():
            stored.read(self.path, encoding="utf-8")
        value = stored.get("ui", "scale", fallback="").strip()
        return value.isdecimal() and int(value) > 0

    def list_themes(self):
        # 主题列表不写死在代码里，直接扫描 themes 目录。
        # 以后新增 qss 文件后，重新打开设置窗口就能自动出现在下拉框。
        themes = [self.DEFAULT_THEME_LABEL]
        if not THEMES_DIR.exists():
            return themes
        return themes + sorted(path.name for path in THEMES_DIR.glob("*.qss"))

    def theme_path(self, theme_name):
        # 下载或界面模块只保存主题文件名，不保存绝对路径；
        # 真正加载时由这里统一转换成可用路径，避免路径逻辑分散。
        if not theme_name or theme_name == self.DEFAULT_THEME_LABEL:
            return None
        path = THEMES_DIR / theme_name
        return path if path.exists() else None

    @staticmethod
    def bool_value(value):
        # ConfigParser 读出来都是字符串，这里统一把常见的"开启"写法转换成布尔值。
        return bool_value(value)

    def resolve_path(self, value):
        # 将配置中的可移植路径（{APP_DIR}、{USER_DOWNLOADS}）解析为真实路径。
        # VersionChecker 等模块需要通过 ConfigManager 解析脚本路径和 EXE 路径。
        return resolve_portable_path(value)

    def portable_path(self, value):
        # 将真实路径反向转为可移植路径，供保存配置时使用。
        return make_portable_path(value)
