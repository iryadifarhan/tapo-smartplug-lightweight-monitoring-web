"""Load and reload the Smart Plug Web Monitor configuration."""

import os
import re
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
from urllib.parse import SplitResult, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from dotenv import dotenv_values
from kasa import Credentials
from pydantic import TypeAdapter, ValidationError

from .models import AppSettings, plugs_by_id
from .smart_plug_manager import SmartPlugManager
from .web_auth import WebCredentials

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_FILE = PROJECT_ROOT / "config" / "settings.yaml"
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"
SETTINGS_ADAPTER = TypeAdapter(AppSettings)
ENVIRONMENT_OVERRIDES = {
    "POLLING_INTERVAL": "polling_interval",
    "WEB_PORT": "web_port",
    "LOG_LEVEL": "log_level",
    "LOG_DIR": "log_directory",
    "SCHEDULE_TIMEZONE": "schedule_timezone",
    "ENERGY_HISTORY": "energy_history",
    "DATA_DIR": "data_directory",
}
HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z")


class ConfigurationError(ValueError):
    """Configuration could not be loaded."""


@dataclass(frozen=True, slots=True, repr=False)
class _LoadedConfiguration:
    settings: AppSettings
    tapo: Credentials
    web: WebCredentials | None
    webhook: SplitResult | None


class ConfigurationManager:
    def __init__(
        self,
        *,
        config_file: str | Path | None = None,
        env_file: str | Path = DEFAULT_ENV_FILE,
    ) -> None:
        self._config_file = config_file
        self._env_file = Path(env_file)
        self._loaded: _LoadedConfiguration | None = None

    def load(self) -> AppSettings:
        """Reload from defaults, YAML, .env, and the process environment."""
        return self._reload().settings

    def create_plug_manager(self) -> SmartPlugManager:
        """Build a manager from the current settings and Tapo credentials."""
        config = self._loaded or self._reload()
        return SmartPlugManager(
            config.settings.smart_plugs,
            polling_interval=config.settings.polling_interval,
            credentials=config.tapo,
        )

    def web_credentials(self) -> WebCredentials | None:
        return (self._loaded or self._reload()).web

    def webhook(self) -> SplitResult | None:
        return (self._loaded or self._reload()).webhook

    def _reload(self) -> _LoadedConfiguration:
        file_env = dotenv_values(self._env_file, interpolate=False)
        environment = {**file_env, **os.environ}
        config_file = self._config_file or environment.get("CONFIG_FILE")
        values = self._load_yaml(config_file)

        for variable, setting in ENVIRONMENT_OVERRIDES.items():
            if (value := environment.get(variable)) is not None:
                values[setting] = value
        if (plugs := environment.get("SMART_PLUGS")) is not None:
            values["smart_plugs"] = self._parse_yaml(plugs, "SMART_PLUGS")

        try:
            settings = SETTINGS_ADAPTER.validate_python(values)
        except ValidationError as error:
            field = ".".join(str(part) for part in error.errors()[0]["loc"])
            raise ConfigurationError(f"Invalid application setting: {field}") from None

        credentials = Credentials(
            environment.get("TAPO_USERNAME") or "",
            environment.get("TAPO_PASSWORD") or "",
        )
        self._validate(settings, credentials)
        web_username = environment.get("WEB_AUTH_USERNAME") or ""
        web_password = environment.get("WEB_AUTH_PASSWORD") or ""
        web_credentials = None
        if web_username or web_password:
            if not web_username.strip() or ":" in web_username or not web_password:
                raise ConfigurationError(
                    "Set both WEB_AUTH_USERNAME and WEB_AUTH_PASSWORD"
                )
            web_credentials = WebCredentials(
                web_username.encode(), web_password.encode()
            )
        webhook = self._parse_webhook(environment.get("WEBHOOK_URL"))
        snapshot = _LoadedConfiguration(settings, credentials, web_credentials, webhook)
        self._loaded = snapshot
        return snapshot

    @staticmethod
    def _parse_webhook(value: str | None) -> SplitResult | None:
        if not value:
            return None
        try:
            url = urlsplit(value)
            if (
                url.scheme in {"http", "https"}
                and url.hostname
                and (url.port is None or url.port > 0)
                and url.username is None
                and not url.fragment
            ):
                return url
        except ValueError:
            pass
        raise ConfigurationError("WEBHOOK_URL must be an absolute HTTP(S) URL")

    @staticmethod
    def _validate(settings: AppSettings, credentials: Credentials) -> None:
        if not 0 < settings.polling_interval <= 10:
            raise ConfigurationError(
                "polling_interval must be between 0 and 10 seconds (exclusive of 0)"
            )
        if not 1 <= settings.web_port <= 65535:
            raise ConfigurationError("web_port must be between 1 and 65535")
        if settings.log_level.upper() not in {
            "DEBUG",
            "INFO",
            "WARNING",
            "ERROR",
            "CRITICAL",
        }:
            raise ConfigurationError(
                "log_level must be DEBUG, INFO, WARNING, ERROR, or CRITICAL"
            )

        for index, plug in enumerate(settings.smart_plugs):
            key = f"smart_plugs.{index}"
            if not plug.name.strip():
                raise ConfigurationError(f"{key}.name must not be blank")
            if plug.type != "p115":
                raise ConfigurationError(f"{key}.type must be p115")
            if not ConfigurationManager._valid_host(plug.ip):
                raise ConfigurationError(
                    f"{key}.ip must be an IPv4 address or hostname"
                )

        if settings.smart_plugs and (
            not credentials.username.strip() or not credentials.password
        ):
            raise ConfigurationError(
                "Set TAPO_USERNAME and TAPO_PASSWORD for configured plugs"
            )

        try:
            ZoneInfo(settings.schedule_timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ConfigurationError(
                "schedule_timezone must be an IANA time zone"
            ) from None
        plugs = plugs_by_id(settings.smart_plugs)
        occupied = set()
        for index, rule in enumerate(settings.schedules):
            key = f"schedules.{index}"
            if rule.plug_id not in plugs:
                raise ConfigurationError(
                    f"{key}.plug_id must refer to a configured plug"
                )
            if rule.at.tzinfo or rule.at.second or rule.at.microsecond:
                raise ConfigurationError(f"{key}.at must use local HH:MM time")
            if not rule.weekdays or any(day not in range(7) for day in rule.weekdays):
                raise ConfigurationError(
                    f"{key}.weekdays must contain values from 0 to 6"
                )
            for day in set(rule.weekdays):
                slot = (rule.plug_id, rule.at, day)
                if slot in occupied:
                    raise ConfigurationError(
                        f"{key} overlaps another schedule for the same plug"
                    )
                occupied.add(slot)

    @staticmethod
    def _valid_host(host: str) -> bool:
        try:
            IPv4Address(host)
            return True
        except ValueError:
            host = host.removesuffix(".")
            return (
                0 < len(host) <= 253
                and not all(char.isdigit() or char == "." for char in host)
                and all(HOST_LABEL.fullmatch(label) for label in host.split("."))
            )

    def _load_yaml(self, config_file: str | Path | None) -> dict[str, object]:
        path = Path(config_file) if config_file else DEFAULT_CONFIG_FILE
        try:
            content = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            if config_file:
                raise ConfigurationError(
                    "Selected configuration file was not found"
                ) from None
            return {}

        values = self._parse_yaml(content, "settings file")
        if values is None:
            return {}
        if not isinstance(values, dict):
            raise ConfigurationError("The settings file must contain a YAML mapping")
        return values

    @staticmethod
    def _parse_yaml(content: str, source: str) -> object:
        try:
            return yaml.safe_load(content)
        except yaml.YAMLError:
            raise ConfigurationError(f"Invalid YAML in {source}") from None
