"""Load and reload the Smart Plug Web Monitor configuration."""

import os
import re
from ipaddress import IPv4Address
from pathlib import Path

import yaml
from dotenv import dotenv_values
from kasa import Credentials
from pydantic import TypeAdapter, ValidationError

from .models import AppSettings
from .smart_plug_manager import SmartPlugManager

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_FILE = PROJECT_ROOT / "config" / "settings.yaml"
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"
SETTINGS_ADAPTER = TypeAdapter(AppSettings)
ENVIRONMENT_OVERRIDES = {
    "POLLING_INTERVAL": "polling_interval",
    "WEB_PORT": "web_port",
    "LOG_LEVEL": "log_level",
    "LOG_DIR": "log_directory",
}
HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z")


class ConfigurationError(ValueError):
    """Configuration could not be loaded."""


class ConfigurationManager:
    def __init__(
        self,
        *,
        config_file: str | Path | None = None,
        env_file: str | Path = DEFAULT_ENV_FILE,
    ) -> None:
        self._config_file = config_file
        self._env_file = Path(env_file)
        self._loaded: tuple[AppSettings, Credentials] | None = None

    def load(self) -> AppSettings:
        """Reload from defaults, YAML, .env, and the process environment."""
        settings, _ = self._reload()
        return settings

    def create_plug_manager(self) -> SmartPlugManager:
        """Build a manager from the current settings and Tapo credentials."""
        settings, credentials = self._loaded or self._reload()
        return SmartPlugManager(
            settings.smart_plugs,
            polling_interval=settings.polling_interval,
            credentials=credentials,
        )

    def _reload(self) -> tuple[AppSettings, Credentials]:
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
        snapshot = (settings, credentials)
        self._loaded = snapshot
        return snapshot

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
