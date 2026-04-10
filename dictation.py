"""flux-kitten: Push-to-talk voice dictation for the kitty terminal.

This is a custom kitty kitten. To use it, add to your kitty.conf:

    map ctrl+shift+d kitten /path/to/dictation.py

Press the shortcut to start dictation. Speak into your microphone.
Press Enter to accept the transcription (inserted into the active window)
or Escape to cancel.
"""

import glob
import site
import sys
import os


def _get_kitten_dir() -> str:
    """Derive this kitten's directory from its code object.

    When kitty loads a custom kitten via ``map ... kitten /path/to/dictation.py``,
    it exec()s the file with only ``{'__name__': 'kitten'}`` in globals --
    ``__file__`` is NOT defined.  We use ``co_filename`` instead, which
    Python's ``compile(src, path, 'exec')`` records from the path argument
    that kitty passes.
    """
    kitten_file = _get_kitten_dir.__code__.co_filename
    return os.path.dirname(os.path.abspath(kitten_file))


def _activate_venv(venv_dir: str) -> None:
    """Add a virtualenv's site-packages to the current interpreter.

    The venv may have been created with a different Python version than
    kitty's embedded one, so we glob for ``lib/python*/site-packages``
    rather than hard-coding the version.
    """
    patterns = [
        os.path.join(venv_dir, "lib", "python*", "site-packages"),
        # Windows-style layout (unlikely for kitty, but defensive)
        os.path.join(venv_dir, "Lib", "site-packages"),
    ]

    for pattern in patterns:
        for sp_dir in glob.glob(pattern):
            if os.path.isdir(sp_dir):
                # site.addsitedir processes .pth files and adds the
                # directory properly, just like activating the venv.
                site.addsitedir(sp_dir)
                return


def _setup_kitten_env() -> None:
    """Set up the Python environment for this kitten.

    Kitty runs custom kittens inside its own embedded Python interpreter
    (``kitty +runpy``), which does not have access to any virtualenv.
    There is no standard kitty mechanism for third-party dependencies.

    **Why this must be called both at module level AND inside main():**

    Kitty's ``import_kitten_main_module()`` wraps the exec() of this file
    inside ``preserve_sys_path()``, which saves ``sys.path`` before exec
    and restores it afterward.  This means any sys.path modifications we
    make at module level (during exec) are **undone** before ``main()``
    is called.  Top-level imports succeed because they happen during exec,
    but lazy/transitive imports at runtime (like ``httpcore`` imported by
    ``httpx`` when Deepgram opens a connection) will fail.

    We call this function at module level (so top-level imports work) AND
    at the start of ``main()`` (so runtime imports work too).
    """
    kitten_dir = _get_kitten_dir()

    # Ensure the kitten directory is on sys.path
    if kitten_dir not in sys.path:
        sys.path.insert(0, kitten_dir)

    # Auto-activate .venv if present
    venv_dir = os.path.join(kitten_dir, ".venv")
    if os.path.isdir(venv_dir):
        _activate_venv(venv_dir)


# Set up paths at module level so top-level imports work during exec().
_setup_kitten_env()

from flux_kitten.audio import AudioRecorder
from flux_kitten.config import load_config
from flux_kitten.transcriber import Transcriber
from flux_kitten.ui import DictationUI, UIResult


def main(args: list[str]) -> str:
    """Kitten entry point -- runs in a child process.

    Opens the microphone, streams audio to Deepgram, shows a live
    transcription overlay, and returns the final transcript.
    """
    # Re-apply path setup: kitty's preserve_sys_path() undoes our
    # module-level sys.path changes before calling main().
    _setup_kitten_env()

    # --- Load config ---
    config = load_config()
    errors = config.validate()
    if errors:
        # Show error UI and let user dismiss
        ui = DictationUI(error_message=errors[0])
        ui.run()
        return ""

    # --- Set up components ---
    recorder = AudioRecorder(
        sample_rate=config.sample_rate,
        channels=config.channels,
        device=config.audio_device,
    )

    try:
        # Start mic capture
        recorder.start()
    except OSError as exc:
        ui = DictationUI(error_message=str(exc))
        ui.run()
        return ""

    transcriber = Transcriber(config, recorder.audio_queue)

    def _status() -> str:
        parts = [
            f"sent: {transcriber.chunks_sent}",
            f"recv: {transcriber.messages_received}",
            f"turns: {transcriber.turn_info_count}",
        ]
        if transcriber.last_message_type:
            parts.append(f"last: {transcriber.last_message_type}")
        return "  ".join(parts)

    ui = DictationUI(
        device_name=recorder.device_name,
        status_fn=_status,
    )

    # Wire up live transcript updates to the UI
    transcriber.on_interim = ui.set_transcript
    transcriber.on_final = ui.set_transcript
    transcriber.on_error = lambda exc: ui.set_error(str(exc))

    try:
        # Start streaming to Deepgram
        transcriber.start()
    except Exception as exc:
        recorder.stop()
        ui = DictationUI(error_message=f"Deepgram connection failed: {exc}")
        ui.run()
        return ""

    try:
        # Run the interactive overlay (blocks until Enter or Escape)
        result, transcript = ui.run()
    finally:
        # Always clean up, regardless of how the UI exited
        recorder.stop()
        transcriber.stop()

    if result == UIResult.ACCEPT:
        return transcript
    return ""


def handle_result(
    args: list[str], answer: str, target_window_id: int, boss
) -> None:
    """Handle the result inside the kitty process.

    Injects the transcription text into the window that was active
    when the kitten was launched.
    """
    if not answer:
        return

    window = boss.window_id_map.get(target_window_id)
    if window is not None:
        window.paste_text(answer)
