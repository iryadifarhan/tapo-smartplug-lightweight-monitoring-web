"""Load and reload the Smart Plug Web Monitor configuration."""

import os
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
}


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
        except ValidationError:
            raise ConfigurationError("Invalid application settings") from None

        credentials = Credentials(
            environment.get("TAPO_USERNAME") or "",
            environment.get("TAPO_PASSWORD") or "",
        )
        snapshot = (settings, credentials)
        self._loaded = snapshot
        return snapshot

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
