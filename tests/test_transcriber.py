"""Tests for the Deepgram transcription module."""

import queue
import threading
from unittest.mock import MagicMock

import pytest

from flux_kitten.config import Config
from flux_kitten.transcriber import Transcriber


def make_config(**overrides):
    """Create a Config with test defaults."""
    defaults = {
        "deepgram_api_key": "test-key-123",
        "model": "flux-general-en",
        "language": "en",
        "encoding": "linear16",
        "sample_rate": 16000,
        "channels": 1,
    }
    defaults.update(overrides)
    return Config(**defaults)


def make_turn_info(transcript: str, event: str = "Update"):
    """Create a mock ListenV2TurnInfo message."""
    mock = MagicMock()
    mock.type = "TurnInfo"
    mock.transcript = transcript
    mock.event = event
    return mock


@pytest.fixture
def audio_queue():
    return queue.Queue()


@pytest.fixture
def transcriber(audio_queue):
    config = make_config()
    return Transcriber(config, audio_queue)


class TestTranscriberInit:
    def test_initial_state(self, transcriber):
        assert transcriber.interim_transcript == ""
        assert transcriber.final_transcript == ""
        assert transcriber.error is None

    def test_no_api_key_raises(self, audio_queue):
        config = make_config(deepgram_api_key=None)
        t = Transcriber(config, audio_queue)
        with pytest.raises(ValueError, match="API key"):
            t.start()


class TestTranscriberMessageHandling:
    """Test the _on_message handler directly without a real WebSocket."""

    def test_interim_update(self, transcriber):
        """Interim messages should update interim_transcript."""
        received = []
        transcriber.on_interim = lambda text: received.append(text)

        msg = make_turn_info("hello world", event="Update")
        transcriber._on_message(msg)

        assert transcriber.interim_transcript == "hello world"
        assert transcriber.final_transcript == ""
        assert len(received) == 1
        assert received[0] == "hello world"

    def test_end_of_turn(self, transcriber):
        """EndOfTurn should move transcript to final."""
        final_received = []
        transcriber.on_final = lambda text: final_received.append(text)

        msg = make_turn_info("hello world", event="EndOfTurn")
        transcriber._on_message(msg)

        assert transcriber.final_transcript == "hello world"
        assert transcriber.interim_transcript == ""
        assert len(final_received) == 1

    def test_multiple_turns_accumulate(self, transcriber):
        """Multiple EndOfTurn events should concatenate."""
        transcriber._on_message(make_turn_info("hello", event="EndOfTurn"))
        transcriber._on_message(make_turn_info("world", event="EndOfTurn"))

        assert transcriber.final_transcript == "hello world"

    def test_interim_shows_full_context(self, transcriber):
        """Interim callback should show final + interim combined."""
        received = []
        transcriber.on_interim = lambda text: received.append(text)

        # First turn completes
        transcriber._on_message(make_turn_info("hello", event="EndOfTurn"))
        # New interim in second turn
        transcriber._on_message(make_turn_info("world", event="Update"))

        # The interim callback should show "hello world" (final + interim)
        assert received[-1] == "hello world"

    def test_ignores_non_turn_info(self, transcriber):
        """Non-TurnInfo messages (like Connected) should be ignored."""
        transcriber.on_interim = MagicMock()

        # A Connected message has type="Connected", not "TurnInfo"
        msg = MagicMock()
        msg.type = "Connected"
        transcriber._on_message(msg)

        transcriber.on_interim.assert_not_called()

    def test_empty_transcript_not_appended(self, transcriber):
        """Empty/whitespace-only EndOfTurn should not add to final."""
        transcriber._on_message(make_turn_info("hello", event="EndOfTurn"))
        transcriber._on_message(make_turn_info("  ", event="EndOfTurn"))

        assert transcriber.final_transcript == "hello"


class TestTranscriberErrorHandling:
    def test_ws_error_sets_error(self, transcriber):
        """WebSocket errors should be captured."""
        error_received = []
        transcriber.on_error = lambda e: error_received.append(e)

        exc = RuntimeError("connection lost")
        transcriber._on_ws_error(exc)

        assert transcriber.error is exc
        assert len(error_received) == 1

    def test_ws_error_string_wrapped(self, transcriber):
        """Non-exception errors should be wrapped in RuntimeError."""
        transcriber._on_ws_error("some error string")
        assert isinstance(transcriber.error, RuntimeError)

    def test_callback_exception_suppressed(self, transcriber):
        """Exceptions in callbacks should not crash the transcriber."""

        def bad_callback(text):
            raise ValueError("callback bug")

        transcriber.on_interim = bad_callback

        # Should not raise
        transcriber._on_message(make_turn_info("test", event="Update"))

        assert transcriber.interim_transcript == "test"
