"""Configuration loading for flux-kitten."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


DEFAULTS = {
    "model": "flux-general-en",
    "language": "en",
    "encoding": "linear16",
    "sample_rate": 16000,
    "channels": 1,
}

# Standard config file locations, checked in order
CONFIG_PATHS = [
    Path.home() / ".config" / "kitty" / "flux-kitten.conf",
]


@dataclass
class Config:
    """Configuration for flux-kitten."""

    deepgram_api_key: Optional[str] = None
    model: str = field(default=DEFAULTS["model"])
    language: str = field(default=DEFAULTS["language"])
    encoding: str = field(default=DEFAULTS["encoding"])
    sample_rate: int = field(default=DEFAULTS["sample_rate"])
    channels: int = field(default=DEFAULTS["channels"])
    audio_device: Optional[str] = None

    def validate(self) -> list[str]:
        """Return a list of validation errors, empty if valid."""
        errors = []
        if not self.deepgram_api_key:
            errors.append(
                "No Deepgram API key configured. "
                "Set 'deepgram_api_key' in flux-kitten.conf "
                "or the DEEPGRAM_API_KEY environment variable."
            )
        if self.sample_rate <= 0:
            errors.append(f"sample_rate must be positive, got {self.sample_rate}")
        if self.channels not in (1, 2):
            errors.append(f"channels must be 1 or 2, got {self.channels}")
        return errors


def parse_config_file(path: Path) -> dict[str, str]:
    """Parse a key=value config file, ignoring comments and blank lines."""
    values = {}
    if not path.exists():
        return values

    with open(path, "r") as f:
        for line_num, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()
            if value:
                values[key] = value
    return values


def load_config(config_path: Optional[Path] = None) -> Config:
    """Load configuration from file and environment.

    Priority (highest to lowest):
    1. Explicit config_path argument
    2. Standard config file locations
    3. Environment variables
    4. Built-in defaults
    """
    config = Config()

    # Load from config file
    file_values: dict[str, str] = {}
    if config_path is not None:
        file_values = parse_config_file(config_path)
    else:
        for path in CONFIG_PATHS:
            file_values = parse_config_file(path)
            if file_values:
                break

    # Apply file values
    if "deepgram_api_key" in file_values:
        config.deepgram_api_key = file_values["deepgram_api_key"]
    if "model" in file_values:
        config.model = file_values["model"]
    if "language" in file_values:
        config.language = file_values["language"]
    if "encoding" in file_values:
        config.encoding = file_values["encoding"]
    if "sample_rate" in file_values:
        try:
            config.sample_rate = int(file_values["sample_rate"])
        except ValueError:
            pass
    if "channels" in file_values:
        try:
            config.channels = int(file_values["channels"])
        except ValueError:
            pass
    if "audio_device" in file_values:
        config.audio_device = file_values["audio_device"]

    # Fall back to environment variables for API key
    if not config.deepgram_api_key:
        config.deepgram_api_key = os.environ.get("DEEPGRAM_API_KEY")

    return config
