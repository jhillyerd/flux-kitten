"""Tests for the audio capture module."""

import queue
import threading
import time
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

from flux_kitten.audio import AudioRecorder, _find_device_by_name


@pytest.fixture
def mock_pyaudio():
    """Mock PyAudio so tests don't need a real audio device."""
    with patch("flux_kitten.audio.pyaudio") as mock_pa_module, \
         patch("flux_kitten.audio._get_pulse_default_source_description") as mock_pulse:
        # Mock the format constant
        mock_pa_module.paInt16 = 8  # actual pyaudio constant value

        # Mock PulseAudio device description lookup
        mock_pulse.return_value = "Test Microphone (PulseAudio)"

        # Mock PyAudio instance
        mock_pa_instance = MagicMock()
        mock_pa_module.PyAudio.return_value = mock_pa_instance

        # Mock default input device info (fallback if PulseAudio unavailable)
        mock_pa_instance.get_default_input_device_info.return_value = {
            "index": 0,
            "name": "Test Microphone",
            "maxInputChannels": 2,
            "defaultSampleRate": 48000.0,
        }

        # Mock stream that returns fake audio data
        mock_stream = MagicMock()
        mock_stream.read.return_value = b"\x00" * 8192
        mock_pa_instance.open.return_value = mock_stream

        yield {
            "module": mock_pa_module,
            "instance": mock_pa_instance,
            "stream": mock_stream,
            "pulse": mock_pulse,
        }


class TestAudioRecorder:
    def test_init_defaults(self, mock_pyaudio):
        recorder = AudioRecorder()
        assert recorder.sample_rate == 16000
        assert recorder.channels == 1
        assert recorder.chunk_size == 4096
        assert not recorder.is_recording
        assert recorder.error is None

    def test_start_opens_stream(self, mock_pyaudio):
        recorder = AudioRecorder(sample_rate=16000, channels=1, chunk_size=4096)
        recorder.start()

        mock_pyaudio["instance"].open.assert_called_once_with(
            format=recorder.audio_format,
            channels=1,
            rate=16000,
            input=True,
            frames_per_buffer=4096,
        )
        assert recorder.is_recording

        recorder.stop()

    def test_stop_cleans_up(self, mock_pyaudio):
        recorder = AudioRecorder()
        recorder.start()
        recorder.stop()

        mock_pyaudio["stream"].stop_stream.assert_called_once()
        mock_pyaudio["stream"].close.assert_called_once()
        mock_pyaudio["instance"].terminate.assert_called_once()
        assert not recorder.is_recording

    def test_audio_data_queued(self, mock_pyaudio):
        fake_data = b"\x01\x02\x03\x04"
        mock_pyaudio["stream"].read.return_value = fake_data

        recorder = AudioRecorder()
        recorder.start()

        # Wait briefly for the capture thread to produce data
        data = recorder.audio_queue.get(timeout=1.0)
        assert data == fake_data

        recorder.stop()

    def test_stop_sends_sentinel(self, mock_pyaudio):
        """Stopping the recorder should put None in the queue to signal EOF."""
        recorder = AudioRecorder()
        recorder.start()
        recorder.stop()

        # Drain the queue until we find the sentinel
        sentinel_found = False
        while True:
            try:
                item = recorder.audio_queue.get(timeout=0.5)
                if item is None:
                    sentinel_found = True
                    break
            except queue.Empty:
                break

        assert sentinel_found

    def test_double_start_raises(self, mock_pyaudio):
        recorder = AudioRecorder()
        recorder.start()
        with pytest.raises(RuntimeError, match="already recording"):
            recorder.start()
        recorder.stop()

    def test_start_no_microphone(self, mock_pyaudio):
        mock_pyaudio["instance"].open.side_effect = OSError("No device")

        recorder = AudioRecorder()
        with pytest.raises(OSError, match="Could not open microphone"):
            recorder.start()

        # Should still clean up PyAudio
        mock_pyaudio["instance"].terminate.assert_called_once()
        assert not recorder.is_recording

    def test_stream_error_sets_error_attribute(self, mock_pyaudio):
        """If the stream raises mid-capture, error should be recorded."""
        call_count = 0

        def read_then_fail(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count > 2:
                raise RuntimeError("Device disconnected")
            return b"\x00" * 100

        mock_pyaudio["stream"].read.side_effect = read_then_fail

        recorder = AudioRecorder()
        recorder.start()

        # Wait for the error to propagate
        sentinel = None
        for _ in range(20):
            try:
                item = recorder.audio_queue.get(timeout=0.2)
                if item is None:
                    sentinel = True
                    break
            except queue.Empty:
                continue

        recorder.stop()
        # Thread should have exited cleanly and sent sentinel
        assert sentinel is True

    def test_device_name_from_pulseaudio(self, mock_pyaudio):
        recorder = AudioRecorder()
        assert recorder.device_name is None
        recorder.start()
        assert recorder.device_name == "Test Microphone (PulseAudio)"
        recorder.stop()

    def test_device_name_falls_back_to_pyaudio(self, mock_pyaudio):
        """When PulseAudio is unavailable, fall back to PyAudio device info."""
        mock_pyaudio["pulse"].return_value = None
        recorder = AudioRecorder()
        recorder.start()
        assert recorder.device_name == "Test Microphone"
        recorder.stop()

    def test_device_name_none_when_both_fail(self, mock_pyaudio):
        mock_pyaudio["pulse"].return_value = None
        mock_pyaudio["instance"].get_default_input_device_info.side_effect = OSError(
            "No default device"
        )
        recorder = AudioRecorder()
        recorder.start()
        assert recorder.device_name is None
        recorder.stop()

    def test_can_restart_after_stop(self, mock_pyaudio):
        recorder = AudioRecorder()
        recorder.start()
        recorder.stop()

        # Should be able to start again
        recorder.start()
        assert recorder.is_recording
        recorder.stop()

    def test_explicit_device_opens_with_index(self, mock_pyaudio):
        """When device= is set, the matching device index is passed to open()."""
        mock_pyaudio["instance"].get_device_count.return_value = 3
        mock_pyaudio["instance"].get_device_info_by_index.side_effect = [
            {"name": "Built-in Output", "maxInputChannels": 0},
            {"name": "USB Headset Mic", "maxInputChannels": 1},
            {"name": "Webcam Mic", "maxInputChannels": 2},
        ]

        recorder = AudioRecorder(device="USB Headset")
        recorder.start()

        mock_pyaudio["instance"].open.assert_called_once_with(
            format=recorder.audio_format,
            channels=1,
            rate=16000,
            input=True,
            frames_per_buffer=4096,
            input_device_index=1,
        )
        assert recorder.device_name == "USB Headset Mic"
        recorder.stop()

    def test_explicit_device_case_insensitive(self, mock_pyaudio):
        """Device name matching should be case-insensitive."""
        mock_pyaudio["instance"].get_device_count.return_value = 2
        mock_pyaudio["instance"].get_device_info_by_index.side_effect = [
            {"name": "Built-in Output", "maxInputChannels": 0},
            {"name": "Blue Yeti Stereo", "maxInputChannels": 2},
        ]

        recorder = AudioRecorder(device="blue yeti")
        recorder.start()

        assert recorder.device_name == "Blue Yeti Stereo"
        recorder.stop()

    def test_explicit_device_not_found_raises(self, mock_pyaudio):
        """If no device matches, start() should raise OSError."""
        mock_pyaudio["instance"].get_device_count.return_value = 1
        mock_pyaudio["instance"].get_device_info_by_index.side_effect = [
            {"name": "Built-in Output", "maxInputChannels": 0},
        ]

        recorder = AudioRecorder(device="Nonexistent Device")
        with pytest.raises(OSError, match="No input device matching"):
            recorder.start()

    def test_default_device_no_device_index(self, mock_pyaudio):
        """When device=None (default), open() should NOT pass input_device_index."""
        recorder = AudioRecorder()
        recorder.start()

        call_kwargs = mock_pyaudio["instance"].open.call_args
        assert "input_device_index" not in call_kwargs.kwargs
        recorder.stop()


class TestFindDeviceByName:
    def test_finds_matching_input_device(self):
        pa = MagicMock()
        pa.get_device_count.return_value = 3
        pa.get_device_info_by_index.side_effect = [
            {"name": "Speaker Output", "maxInputChannels": 0},
            {"name": "Webcam Microphone", "maxInputChannels": 1},
            {"name": "USB Audio", "maxInputChannels": 2},
        ]

        idx, name = _find_device_by_name(pa, "Webcam")
        assert idx == 1
        assert name == "Webcam Microphone"

    def test_skips_output_only_devices(self):
        pa = MagicMock()
        pa.get_device_count.return_value = 2
        pa.get_device_info_by_index.side_effect = [
            {"name": "USB Audio Output", "maxInputChannels": 0},
            {"name": "USB Audio Input", "maxInputChannels": 1},
        ]

        idx, name = _find_device_by_name(pa, "USB Audio")
        assert idx == 1
        assert name == "USB Audio Input"

    def test_case_insensitive_match(self):
        pa = MagicMock()
        pa.get_device_count.return_value = 1
        pa.get_device_info_by_index.side_effect = [
            {"name": "Blue Yeti Stereo", "maxInputChannels": 2},
        ]

        idx, name = _find_device_by_name(pa, "blue yeti")
        assert idx == 0
        assert name == "Blue Yeti Stereo"

    def test_raises_when_no_match(self):
        pa = MagicMock()
        pa.get_device_count.return_value = 1
        pa.get_device_info_by_index.side_effect = [
            {"name": "Built-in Mic", "maxInputChannels": 1},
        ]

        with pytest.raises(OSError, match="No input device matching"):
            _find_device_by_name(pa, "Nonexistent")
