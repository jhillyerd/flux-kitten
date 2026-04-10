"""Real-time transcription via Deepgram Listen v2 WebSocket."""

import json
import logging
import queue
import threading
from typing import Any, Callable, Optional

from deepgram import DeepgramClient
from deepgram.core.events import EventType

from .config import Config

logger = logging.getLogger(__name__)


class Transcriber:
    """Streams audio to Deepgram and collects transcription results.

    Runs two background threads:
    - A sender thread that reads audio chunks from a queue and sends them
      to the Deepgram WebSocket.
    - A listener thread that runs start_listening() to receive events.

    Usage:
        transcriber = Transcriber(config, audio_queue)
        transcriber.on_interim = lambda text: update_ui(text)
        transcriber.on_final = lambda text: save_result(text)
        transcriber.start()
        # ... audio_queue is being filled by AudioRecorder ...
        transcriber.stop()
        print(transcriber.final_transcript)
    """

    def __init__(self, config: Config, audio_queue: queue.Queue[Optional[bytes]]):
        self._config = config
        self._audio_queue = audio_queue

        # Callbacks (set by the caller)
        self.on_interim: Optional[Callable[[str], None]] = None
        self.on_final: Optional[Callable[[str], None]] = None
        self.on_error: Optional[Callable[[Exception], None]] = None

        # State
        self._interim_transcript: str = ""
        self._final_transcript: str = ""
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._error: Optional[Exception] = None

        # Diagnostics
        self._chunks_sent: int = 0
        self._messages_received: int = 0
        self._last_message_type: str = ""
        self._turn_info_count: int = 0

        # Threads
        self._sender_thread: Optional[threading.Thread] = None
        self._listener_thread: Optional[threading.Thread] = None

        # Deepgram connection (set during start)
        self._connection: Any = None
        self._context_manager: Any = None

    @property
    def interim_transcript(self) -> str:
        """Current interim (in-progress) transcription text."""
        with self._lock:
            return self._interim_transcript

    @property
    def final_transcript(self) -> str:
        """Accumulated final transcription text."""
        with self._lock:
            return self._final_transcript

    @property
    def error(self) -> Optional[Exception]:
        """Last error encountered, if any."""
        return self._error

    @property
    def chunks_sent(self) -> int:
        """Number of audio chunks sent to Deepgram."""
        return self._chunks_sent

    @property
    def messages_received(self) -> int:
        """Number of transcription messages received from Deepgram."""
        return self._messages_received

    @property
    def last_message_type(self) -> str:
        """Type name of the last message received from Deepgram."""
        return self._last_message_type

    @property
    def turn_info_count(self) -> int:
        """Number of TurnInfo messages received (subset of messages_received)."""
        return self._turn_info_count

    def start(self) -> None:
        """Open the Deepgram WebSocket and start streaming.

        Raises:
            RuntimeError: If already running.
            ValueError: If API key is not configured.
        """
        if self._sender_thread is not None:
            raise RuntimeError("Transcriber is already running")

        if not self._config.deepgram_api_key:
            raise ValueError("Deepgram API key is required")

        self._stop_event.clear()
        self._error = None

        client = DeepgramClient(api_key=self._config.deepgram_api_key)

        # Build connection params
        connect_kwargs: dict[str, Any] = {
            "model": self._config.model,
        }
        if self._config.encoding:
            connect_kwargs["encoding"] = self._config.encoding
        if self._config.sample_rate:
            connect_kwargs["sample_rate"] = self._config.sample_rate

        # Open the WebSocket connection
        self._context_manager = client.listen.v2.connect(**connect_kwargs)
        self._connection = self._context_manager.__enter__()

        # Register event handlers
        self._connection.on(EventType.MESSAGE, self._on_message)
        self._connection.on(EventType.ERROR, self._on_ws_error)
        self._connection.on(EventType.CLOSE, self._on_close)

        # Start the listener thread (blocking call to start_listening)
        self._listener_thread = threading.Thread(
            target=self._listen_loop, daemon=True
        )
        self._listener_thread.start()

        # Start the sender thread
        self._sender_thread = threading.Thread(
            target=self._send_loop, daemon=True
        )
        self._sender_thread.start()

    def stop(self) -> None:
        """Stop streaming and close the connection."""
        self._stop_event.set()

        # Signal the sender to stop by putting a sentinel
        try:
            self._audio_queue.put(None)
        except Exception:
            pass

        # Close the stream gracefully
        if self._connection is not None:
            try:
                self._connection.send_close_stream()
            except Exception:
                pass

        # Wait for threads
        if self._sender_thread is not None:
            self._sender_thread.join(timeout=3.0)
            self._sender_thread = None

        if self._listener_thread is not None:
            self._listener_thread.join(timeout=3.0)
            self._listener_thread = None

        # Clean up the context manager
        if self._context_manager is not None:
            try:
                self._context_manager.__exit__(None, None, None)
            except Exception:
                pass
            self._context_manager = None
            self._connection = None

    def _send_loop(self) -> None:
        """Read audio chunks from the queue and send them to Deepgram."""
        try:
            while not self._stop_event.is_set():
                try:
                    chunk = self._audio_queue.get(timeout=0.1)
                except queue.Empty:
                    continue

                if chunk is None:
                    # Sentinel from AudioRecorder -- stop sending
                    break

                try:
                    self._connection.send_media(chunk)
                    self._chunks_sent += 1
                except Exception as exc:
                    logger.error("Error sending audio: %s", exc)
                    self._error = exc
                    if self.on_error:
                        self.on_error(exc)
                    break
        except Exception as exc:
            logger.error("Send loop error: %s", exc)
            self._error = exc
            if self.on_error:
                self.on_error(exc)

    def _listen_loop(self) -> None:
        """Run start_listening() which blocks until connection closes."""
        try:
            self._connection.start_listening()
        except Exception as exc:
            logger.error("Listen loop error: %s", exc)
            self._error = exc
            if self.on_error:
                self.on_error(exc)

    def _on_message(self, message: Any) -> None:
        """Handle incoming transcription messages."""
        self._messages_received += 1

        # NOTE: We check message.type instead of using isinstance() because
        # the Deepgram SDK v6.x has a union-type discrimination bug --
        # construct_type() always resolves to the first union member
        # (ListenV2Connected) due to `Any` in the Literal type unions.
        msg_type = getattr(message, "type", None)
        self._last_message_type = str(msg_type) if msg_type else type(message).__name__

        if msg_type != "TurnInfo":
            logger.debug("Non-turn message: type=%s", msg_type)
            return

        self._turn_info_count += 1

        transcript = getattr(message, "transcript", None)
        if transcript is None:
            return

        event = getattr(message, "event", None)

        with self._lock:
            if event == "EndOfTurn":
                # Final result for this turn -- append to final transcript
                if transcript.strip():
                    if self._final_transcript:
                        self._final_transcript += " " + transcript.strip()
                    else:
                        self._final_transcript = transcript.strip()
                self._interim_transcript = ""

                if self.on_final:
                    try:
                        self.on_final(self._final_transcript)
                    except Exception:
                        pass
            else:
                # Interim result -- update the live preview
                self._interim_transcript = transcript

                if self.on_interim:
                    try:
                        display = self._final_transcript
                        if display and self._interim_transcript:
                            display += " " + self._interim_transcript
                        elif self._interim_transcript:
                            display = self._interim_transcript
                        self.on_interim(display)
                    except Exception:
                        pass

    def _on_ws_error(self, error: Any) -> None:
        """Handle WebSocket errors."""
        logger.error("Deepgram WebSocket error: %s", error)
        if isinstance(error, Exception):
            self._error = error
        else:
            self._error = RuntimeError(str(error))

        if self.on_error:
            try:
                self.on_error(self._error)
            except Exception:
                pass

    def _on_close(self, _: Any) -> None:
        """Handle WebSocket close."""
        logger.debug("Deepgram WebSocket closed")
