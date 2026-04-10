"""Tests for configuration loading."""

import os
from pathlib import Path

import pytest

from flux_kitten.config import Config, load_config, parse_config_file


@pytest.fixture
def tmp_config(tmp_path):
    """Create a temporary config file and return its path."""

    def _write(content: str) -> Path:
        p = tmp_path / "flux-kitten.conf"
        p.write_text(content)
        return p

    return _write


class TestParseConfigFile:
    def test_empty_file(self, tmp_config):
        path = tmp_config("")
        assert parse_config_file(path) == {}

    def test_comments_and_blanks(self, tmp_config):
        path = tmp_config("# comment\n\n# another comment\n")
        assert parse_config_file(path) == {}

    def test_key_value_pairs(self, tmp_config):
        path = tmp_config("model = nova-3\nlanguage = es\n")
        result = parse_config_file(path)
        assert result == {"model": "nova-3", "language": "es"}

    def test_strips_whitespace(self, tmp_config):
        path = tmp_config("  model  =  nova-3  \n")
        result = parse_config_file(path)
        assert result == {"model": "nova-3"}

    def test_ignores_lines_without_equals(self, tmp_config):
        path = tmp_config("this is not a valid line\nmodel = nova-3\n")
        result = parse_config_file(path)
        assert result == {"model": "nova-3"}

    def test_nonexistent_file(self, tmp_path):
        path = tmp_path / "nonexistent.conf"
        assert parse_config_file(path) == {}

    def test_value_with_equals_sign(self, tmp_config):
        path = tmp_config("deepgram_api_key = abc=def=123\n")
        result = parse_config_file(path)
        assert result == {"deepgram_api_key": "abc=def=123"}


class TestLoadConfig:
    def test_defaults(self, monkeypatch):
        monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
        config = load_config(config_path=Path("/nonexistent/path.conf"))
        assert config.model == "flux-general-en"
        assert config.language == "en"
        assert config.encoding == "linear16"
        assert config.sample_rate == 16000
        assert config.channels == 1
        assert config.deepgram_api_key is None

    def test_loads_from_file(self, tmp_config, monkeypatch):
        monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
        path = tmp_config(
            "deepgram_api_key = test-key-123\n"
            "model = nova-3\n"
            "sample_rate = 48000\n"
            "channels = 2\n"
        )
        config = load_config(config_path=path)
        assert config.deepgram_api_key == "test-key-123"
        assert config.model == "nova-3"
        assert config.sample_rate == 48000
        assert config.channels == 2

    def test_env_var_fallback(self, monkeypatch):
        monkeypatch.setenv("DEEPGRAM_API_KEY", "env-key-456")
        config = load_config(config_path=Path("/nonexistent/path.conf"))
        assert config.deepgram_api_key == "env-key-456"

    def test_file_takes_precedence_over_env(self, tmp_config, monkeypatch):
        monkeypatch.setenv("DEEPGRAM_API_KEY", "env-key")
        path = tmp_config("deepgram_api_key = file-key\n")
        config = load_config(config_path=path)
        assert config.deepgram_api_key == "file-key"

    def test_invalid_sample_rate_keeps_default(self, tmp_config, monkeypatch):
        monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
        path = tmp_config("sample_rate = not_a_number\n")
        config = load_config(config_path=path)
        assert config.sample_rate == 16000

    def test_invalid_channels_keeps_default(self, tmp_config, monkeypatch):
        monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
        path = tmp_config("channels = banana\n")
        config = load_config(config_path=path)
        assert config.channels == 1

    def test_loads_audio_device(self, tmp_config, monkeypatch):
        monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
        path = tmp_config("audio_device = Blue Yeti\n")
        config = load_config(config_path=path)
        assert config.audio_device == "Blue Yeti"

    def test_audio_device_default_is_none(self, monkeypatch):
        monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
        config = load_config(config_path=Path("/nonexistent/path.conf"))
        assert config.audio_device is None


class TestConfigValidation:
    def test_valid_config(self):
        config = Config(deepgram_api_key="test-key")
        assert config.validate() == []

    def test_missing_api_key(self):
        config = Config()
        errors = config.validate()
        assert len(errors) == 1
        assert "API key" in errors[0]

    def test_invalid_sample_rate(self):
        config = Config(deepgram_api_key="key", sample_rate=-1)
        errors = config.validate()
        assert any("sample_rate" in e for e in errors)

    def test_invalid_channels(self):
        config = Config(deepgram_api_key="key", channels=5)
        errors = config.validate()
        assert any("channels" in e for e in errors)
