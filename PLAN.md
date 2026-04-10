# flux-kitten: Push-to-Talk Voice Dictation for Kitty Terminal

## Overview

A custom kitty "kitten" that provides push-to-talk voice dictation. The user presses a keyboard shortcut (e.g. `ctrl+shift+d`), a TUI overlay appears showing a live transcription preview, audio streams to Deepgram's Listen v2 WebSocket API in real-time, and when the user presses Enter/Escape, the overlay closes and the final transcription is injected as typed text into the previously active kitty window.

## Architecture

```
kitty.conf shortcut
        |
        v
  main() process          Deepgram Listen v2 WebSocket
  ┌──── P────────┐         ┌────── ────────────────┐
  │ TUI overlay  │ ------> │ wss://api.deepgram.com│
  │ (curses-like)│ <------ │ flux-general-en model │
  │              │         └────── ────────────────┘
  │ PyAudio mic  │
  │ capture loop │
  └──────┬───────┘
         │ returns final transcript
         v
  handle_result()
  ┌─────────────┐
  │ boss.call_  │ --> send-text to target window
  │ remote_ctrl │
  └─────────────┘
```

**Key design choice:** The kitten `main()` function runs in its own process and handles the full overlay UI + audio capture + Deepgram WebSocket. It returns the final transcript string. `handle_result()` runs inside kitty and uses `boss.call_remote_control()` with `send-text` to inject the transcript into the original window.

## Project Structure

```
flux-kitten/
├── dictation.py              # The kitten entry point (main + handle_result)
├── flux_kitten/              # Package for internal modules
│   ├── __init__.py
│   ├── audio.py              # PyAudio microphone capture (threaded producer)
│   ├── transcriber.py        # Deepgram v2 WebSocket client (consumer)
│   ├── ui.py                 # Terminal UI overlay (recording state, live text)
│   └── config.py             # Config file loading and defaults
├── flux-kitten.conf          # Example/default config file
├── pyproject.toml            # Project metadata, dependencies
├── requirements.txt          # Pip-installable dependencies
├── tests/
│   ├── test_audio.py
│   ├── test_transcriber.py
│   ├── test_config.py
│   └── test_ui.py
├── .gitignore
└── README.md                 # Setup and usage instructions
```

## Phases

### Phase 1: Project Scaffolding and Config
**Goal:** Working project skeleton with configuration loading.

- Initialize `pyproject.toml` with metadata and dependencies (`deepgram-sdk>=6.0`, `pyaudio`)
- Create `requirements.txt`
- Create `.gitignore`
- Implement `flux_kitten/config.py`:
  - Load from `~/.config/kitty/flux-kitten.conf`
  - Settings: `deepgram_api_key`, `model` (default: `flux-general-en`), `language` (default: `en`), `encoding` (default: `linear16`), `sample_rate` (default: `16000`), `channels` (default: `1`)
  - Fall back to `DEEPGRAM_API_KEY` env var if not in config
- Create example `flux-kitten.conf`
- Unit tests for config loading

### Phase 2: Audio Capture Module
**Goal:** Reliable microphone capture that produces audio chunks.

- Implement `flux_kitten/audio.py`:
  - `AudioRecorder` class using PyAudio
  - Opens default input device, linear16 PCM, 16kHz, mono
  - Runs capture in a background thread
  - Provides a `queue.Queue` of audio chunks (bytes)
  - `start()` / `stop()` methods
  - Clean resource teardown on stop
- Unit tests with mock PyAudio

### Phase 3: Deepgram Streaming Transcription
**Goal:** Working real-time transcription via Deepgram Listen v2 WebSocket.

- Implement `flux_kitten/transcriber.py`:
  - `Transcriber` class wrapping Deepgram Python SDK's `client.listen.v2.connect()`
  - Accepts an audio queue, sends chunks to WebSocket
  - Registers event handlers for `MESSAGE`, `ERROR`, `CLOSE`
  - Tracks interim transcription (for live preview) and final transcription
  - Provides callbacks: `on_interim(text)`, `on_final(text)`, `on_error(err)`
  - Thread-safe access to current transcript state
- Integration test (can be skipped in CI without API key)

### Phase 4: Terminal UI Overlay
**Goal:** A working TUI that shows recording status and live transcription.

- Implement `flux_kitten/ui.py`:
  - Uses Python's `curses` or raw ANSI escape codes for the overlay
  - Alternate screen buffer (so original terminal content is preserved)
  - Displays:
    - Header: "Deepgram Dictation" with recording indicator (pulsing dot or `[REC]`)
    - Live interim transcription text (updated as results come in)
    - Footer: keybindings help (`Enter: accept | Escape: cancel`)
  - Handles keyboard input:
    - `Enter` -> accept transcription, return final text
    - `Escape` -> cancel, return empty string
  - Thread-safe UI updates from transcription callbacks
- Tests for UI state management (not curses rendering)

### Phase 5: Kitten Integration and Assembly
**Goal:** Wire everything together into a working kitty kitten.

- Implement `dictation.py`:
  - `main(args)`:
    1. Load config
    2. Validate API key is present (show error UI if not)
    3. Start `AudioRecorder`
    4. Start `Transcriber` with audio queue
    5. Run UI overlay, passing transcriber callbacks for live updates
    6. On Enter: stop recording, wait for final transcript, return it
    7. On Escape: stop recording, return empty string
    8. Clean up all resources
  - `handle_result(args, answer, target_window_id, boss)`:
    1. If `answer` is non-empty, use `boss.call_remote_control()` with `send-text` to type the transcript into the target window
    2. If empty (cancelled), do nothing
- Document `kitty.conf` mapping:
  ```
  map ctrl+shift+d kitten /path/to/dictation.py
  ```

### Phase 6: Polish and Documentation
**Goal:** Production-ready with docs and error handling.

- Error handling for all failure modes:
  - No microphone available
  - Invalid/missing API key
  - Network errors during WebSocket connection
  - Deepgram API errors
- Graceful degradation (show error in overlay, don't crash kitty)
- Write `README.md` with:
  - Prerequisites (Python 3.8+, PyAudio system deps, Deepgram account)
  - Installation steps
  - Configuration reference
  - Usage guide
  - Troubleshooting

## Dependencies

| Package | Purpose | Version |
|---------|---------|---------|
| `deepgram-sdk` | Deepgram API client (Listen v2 WebSocket) | `>=6.0` |
| `pyaudio` | Microphone audio capture | `>=0.2.13` |

**System dependencies:** `portaudio19-dev` (Debian/Ubuntu) or `portaudio` (macOS brew) for PyAudio.

**No additional dependencies** -- `curses` is in Python's stdlib; the kitten API (`kitty.boss`, `kittens.tui.handler`) comes from kitty itself.

## Key Technical Decisions

1. **Listen v2 (not v1):** Per user preference. Uses the `flux-general-en` model with contextual turn detection.

2. **Two-process model:** Kitty kittens inherently run `main()` in a child process. This is actually ideal -- the audio capture and WebSocket don't block kitty's event loop. `handle_result()` runs in kitty's process to inject text.

3. **Threading inside main():** Audio capture runs in one thread, Deepgram WebSocket in another, UI in the main thread. Communication via `queue.Queue` and callbacks.

4. **send-text for injection:** The transcription is sent as keystrokes to the target window. This means it works with any program running in that window (shell, vim, etc.) as if the user typed it.

## Risks and Mitigations

| Risk | Mitigation |
|------|-----------|
| PyAudio requires system-level PortAudio lib | Document in README; could add `sounddevice` as fallback later |
| Deepgram SDK v6 is relatively new (Fern-generated) | Pin to `>=6.0`, SDK has stable WebSocket API |
| Kitten TUI API is somewhat underdocumented | Keep UI simple (curses or raw ANSI), avoid deep kitty TUI internals |
| Audio latency / choppy streaming | Use small chunk size (e.g. 4096 frames), dedicated thread |
