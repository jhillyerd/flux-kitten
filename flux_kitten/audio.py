"""Microphone audio capture using PyAudio."""

import json
import queue
import subprocess
import threading
from typing import Optional

import pyaudio


def _get_pulse_default_source_description() -> Optional[str]:
    """Query PulseAudio/PipeWire for the default source's description.

    Returns the human-readable description (e.g. "Arctis Nova Pro Wireless Mono")
    or None if pactl is unavailable or the query fails.
    """
    try:
        default_name = subprocess.run(
            ["pactl", "get-default-source"],
            capture_output=True, text=True, timeout=2,
        ).stdout.strip()
        if not default_name:
            return None

        result = subprocess.run(
            ["pactl", "-f", "json", "list", "sources"],
            capture_output=True, text=True, timeout=2,
        )
        sources = json.loads(result.stdout)
        for source in sources:
            if source.get("name") == default_name:
                return source.get("description")
    except Exception:
        return None
    return None


def _find_device_by_name(
    pa: pyaudio.PyAudio, name: str,
) -> tuple[int, str]:
    """Find an input device whose name contains the given substring.

    The search is case-insensitive.  Returns ``(device_index, device_name)``
    for the first matching device that has at least one input channel.

    Raises:
        OSError: If no matching input device is found.
    """
    name_lower = name.lower()
    count = pa.get_device_count()
    for i in range(count):
        info = pa.get_device_info_by_index(i)
        if info.get("maxInputChannels", 0) < 1:
            continue
        device_name = info.get("name", "")
        if name_lower in device_name.lower():
            return i, device_name
    raise OSError(
        f"No input device matching '{name}' found. "
        f"Check available devices and your audio_device setting."
    )


class AudioRecorder:
    """Captures audio from the microphone in a background thread.

    Audio chunks are placed into a queue for consumption by the transcriber.

    Usage:
        recorder = AudioRecorder(sample_rate=16000, channels=1, chunk_size=4096)
        recorder.start()
        # ... read from recorder.audio_queue ...
        recorder.stop()
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        channels: int = 1,
        chunk_size: int = 4096,
        audio_format: int = pyaudio.paInt16,
        device: Optional[str] = None,
    ):
        self.sample_rate = sample_rate
        self.channels = channels
        self.chunk_size = chunk_size
        self.audio_format = audio_format
        self._requested_device = device

        self.audio_queue: queue.Queue[bytes] = queue.Queue()
        self._pa: Optional[pyaudio.PyAudio] = None
        self._stream: Optional[pyaudio.Stream] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._error: Optional[Exception] = None
        self._device_name: Optional[str] = None

    @property
    def is_recording(self) -> bool:
        """Whether the recorder is currently capturing audio."""
        return self._thread is not None and self._thread.is_alive()

    @property
    def error(self) -> Optional[Exception]:
        """The last error encountered during recording, if any."""
        return self._error

    @property
    def device_name(self) -> Optional[str]:
        """The name of the audio input device in use, or None if not started."""
        return self._device_name

    def start(self) -> None:
        """Start capturing audio from the microphone.

        If a device name was provided at construction time, that device is
        looked up by substring match.  Otherwise the system default is used.

        Raises:
            RuntimeError: If the recorder is already running.
            OSError: If no microphone is available or the requested device
                     cannot be found.
        """
        if self.is_recording:
            raise RuntimeError("AudioRecorder is already recording")

        self._stop_event.clear()
        self._error = None

        # Initialize PyAudio and open stream on the calling thread so
        # errors surface immediately rather than silently in the bg thread.
        self._pa = pyaudio.PyAudio()

        # Resolve device index and friendly name
        device_index: Optional[int] = None
        if self._requested_device is not None:
            device_index, self._device_name = _find_device_by_name(
                self._pa, self._requested_device,
            )
        else:
            self._device_name = _get_pulse_default_source_description()
            if self._device_name is None:
                # Fall back to PyAudio's device info
                try:
                    default_info = self._pa.get_default_input_device_info()
                    self._device_name = default_info.get("name")
                except (OSError, IOError):
                    self._device_name = None

        try:
            open_kwargs = dict(
                format=self.audio_format,
                channels=self.channels,
                rate=self.sample_rate,
                input=True,
                frames_per_buffer=self.chunk_size,
            )
            if device_index is not None:
                open_kwargs["input_device_index"] = device_index
            self._stream = self._pa.open(**open_kwargs)
        except OSError as exc:
            self._cleanup_pa()
            raise OSError(
                "Could not open microphone. "
                "Check that an audio input device is available."
            ) from exc

        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop capturing audio and release resources."""
        self._stop_event.set()

        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

        self._cleanup_pa()

    def _capture_loop(self) -> None:
        """Read audio chunks from the stream and enqueue them."""
        try:
            while not self._stop_event.is_set():
                try:
                    data = self._stream.read(
                        self.chunk_size, exception_on_overflow=False
                    )
                    self.audio_queue.put(data)
                except OSError:
                    # Stream was closed or device disconnected
                    break
        except Exception as exc:
            self._error = exc
        finally:
            # Signal end of stream to consumers
            self.audio_queue.put(None)

    def _cleanup_pa(self) -> None:
        """Terminate the PyAudio instance."""
        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None
