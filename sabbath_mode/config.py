"""Configuration: a TOML (or INI) file, overridable by environment variables.

Every key can be set in the file (any section/table) or as an environment
variable named ``SABBATH_MODE_<KEY>`` (upper case). Environment variables win.

The default file is ~/.config/sabbath-mode/config.toml, falling back to
config.ini. TOML needs Python 3.11+ (tomllib) or the `tomli` package; INI works
on any Python 3.9+.
"""

from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

DEFAULT_CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "sabbath-mode"
DEFAULT_TOML_PATH = DEFAULT_CONFIG_DIR / "config.toml"
DEFAULT_INI_PATH = DEFAULT_CONFIG_DIR / "config.ini"
DEFAULT_CONFIG_PATH = DEFAULT_TOML_PATH if DEFAULT_TOML_PATH.exists() or not DEFAULT_INI_PATH.exists() else DEFAULT_INI_PATH
DEFAULT_UNIT_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd" / "user"


class ConfigError(Exception):
    pass


@dataclass
class Config:
    # SmartThings
    device_id: str = ""
    component: str = "main"
    token_file: Path = DEFAULT_CONFIG_DIR / "token.json"
    # Location (one of zip / geonameid)
    zip: str = ""
    geonameid: str = ""
    candle_minutes: int = 18
    havdalah_minutes: Optional[int] = None  # None = Hebcal default (tzeit, sun 8.5 deg below horizon)
    israel: bool = False
    # Schedule
    on_offset_minutes: int = 30   # turn on this many minutes BEFORE candle lighting
    off_offset_minutes: int = 10  # turn off this many minutes AFTER Havdalah
    horizon_days: int = 21
    watch_after_minutes: int = 60  # watchdog keeps checking it's OFF this long after the off-time
    unit_dir: Path = DEFAULT_UNIT_DIR
    systemd_scope: str = "user"   # "user" (systemctl --user) or "system"
    # Command behavior
    retries: int = 5
    retry_delay_seconds: int = 60
    source: Path = field(default=DEFAULT_CONFIG_PATH)

    def location_params(self) -> dict:
        if self.geonameid:
            return {"geonameid": self.geonameid}
        if self.zip:
            return {"zip": self.zip}
        raise ConfigError("Set a location: zip or geonameid")

    def require_device(self) -> str:
        if not self.device_id:
            raise ConfigError("Set device_id (run `sabbath-mode devices` to find it)")
        return self.device_id


_INT_KEYS = {"candle_minutes", "on_offset_minutes", "off_offset_minutes",
             "horizon_days", "watch_after_minutes", "retries", "retry_delay_seconds"}
_BOOL_KEYS = {"israel"}
_PATH_KEYS = {"token_file", "unit_dir"}


def _coerce(key: str, raw):
    if not isinstance(raw, str):        # TOML already typed it
        raw = str(raw).lower() if isinstance(raw, bool) else str(raw)
    raw = raw.strip()
    if key in _INT_KEYS:
        return int(raw)
    if key == "havdalah_minutes":
        return int(raw) if raw else None
    if key in _BOOL_KEYS:
        return raw.lower() in ("1", "true", "yes", "on")
    if key in _PATH_KEYS:
        return Path(os.path.expanduser(raw))
    return raw


def _read_toml(path: Path) -> dict:
    try:
        import tomllib  # Python 3.11+
    except ModuleNotFoundError:
        try:
            import tomli as tomllib  # type: ignore
        except ModuleNotFoundError:
            raise ConfigError(f"{path}: reading TOML needs Python 3.11+ or `pip install tomli`; "
                              "or use an INI file (see config.example.ini)") from None
    with open(path, "rb") as fh:
        doc = tomllib.load(fh)
    flat = {}
    for name, val in doc.items():
        if isinstance(val, dict):
            for key, v in val.items():
                flat[key] = (name, v)
        else:
            flat[name] = ("(top level)", val)
    return flat


def _read_ini(path: Path) -> dict:
    parser = configparser.ConfigParser()
    parser.read(path)
    return {key: (section, raw) for section in parser.sections() for key, raw in parser.items(section)}


def load(path: Optional[Path] = None) -> Config:
    path = Path(path or os.environ.get("SABBATH_MODE_CONFIG") or DEFAULT_CONFIG_PATH)
    cfg = Config(source=path)
    known = set(Config.__dataclass_fields__) - {"source"}

    values = {}
    if path.exists():
        entries = _read_toml(path) if path.suffix == ".toml" else _read_ini(path)
        for key, (section, raw) in entries.items():
            if key not in known:
                raise ConfigError(f"{path}: unknown key '{key}' in [{section}]")
            values[key] = raw
    for key in known:
        env = os.environ.get(f"SABBATH_MODE_{key.upper()}")
        if env is not None:
            values[key] = env

    for key, raw in values.items():
        try:
            setattr(cfg, key, _coerce(key, raw))
        except ValueError as exc:
            raise ConfigError(f"Bad value for {key}: {raw!r} ({exc})") from exc

    if cfg.systemd_scope not in ("user", "system"):
        raise ConfigError("systemd_scope must be 'user' or 'system'")
    return cfg
