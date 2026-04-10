"""Tests for the UI module.

These test the state management and word-wrapping logic, not actual
terminal rendering (which requires a real TTY).
"""

import threading

import pytest

from flux_kitten.ui import DictationUI, UIResult, _word_wrap


class TestWordWrap:
    def test_empty_string(self):
        assert _word_wrap("", 40) == []

    def test_single_word(self):
        assert _word_wrap("hello", 40) == ["hello"]

    def test_fits_on_one_line(self):
        assert _word_wrap("hello world", 40) == ["hello world"]

    def test_wraps_at_width(self):
        result = _word_wrap("hello world foo", 11)
        assert result == ["hello world", "foo"]

    def test_long_word_not_broken(self):
        result = _word_wrap("superlongword short", 10)
        assert result == ["superlongword", "short"]

    def test_multiple_wraps(self):
        text = "one two three four five six"
        result = _word_wrap(text, 10)
        assert result == ["one two", "three four", "five six"]

    def test_preserves_single_spaces(self):
        result = _word_wrap("a b c d e", 5)
        assert result == ["a b c", "d e"]


class TestDictationUI:
    def test_initial_state(self):
        ui = DictationUI()
        assert ui._transcript == ""
        assert ui._error is None

    def test_set_transcript_thread_safe(self):
        ui = DictationUI()
        results = []
        barrier = threading.Barrier(3)

        def writer(text):
            barrier.wait()
            ui.set_transcript(text)
            results.append(True)

        threads = [
            threading.Thread(target=writer, args=(f"text-{i}",))
            for i in range(3)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=2.0)

        # All writes should complete without error
        assert len(results) == 3
        # Final transcript should be one of the values
        assert ui._transcript.startswith("text-")

    def test_set_error(self):
        ui = DictationUI()
        ui.set_error("connection failed")
        assert ui._error == "connection failed"

    def test_error_in_constructor(self):
        ui = DictationUI(error_message="no mic")
        assert ui._error == "no mic"

    def test_needs_redraw_set_on_transcript_change(self):
        ui = DictationUI()
        ui._needs_redraw.clear()
        ui.set_transcript("new text")
        assert ui._needs_redraw.is_set()

    def test_needs_redraw_set_on_error(self):
        ui = DictationUI()
        ui._needs_redraw.clear()
        ui.set_error("oops")
        assert ui._needs_redraw.is_set()


class TestUIResult:
    def test_accept_value(self):
        assert UIResult.ACCEPT.value == "accept"

    def test_cancel_value(self):
        assert UIResult.CANCEL.value == "cancel"
