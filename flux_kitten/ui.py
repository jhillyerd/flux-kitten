"""Terminal UI overlay for voice dictation.

Uses ANSI escape codes and raw terminal mode to display a recording overlay
on the alternate screen buffer. This preserves the original terminal content
and restores it when the overlay closes.
"""

import os
import select
import sys
import termios
import threading
import time
import tty
from enum import Enum
from typing import Callable, Optional


class UIResult(Enum):
    """Outcome of the UI session."""
    ACCEPT = "accept"
    CANCEL = "cancel"


# ANSI escape codes
ESC = "\033"
CSI = f"{ESC}["
ALT_SCREEN_ON = f"{CSI}?1049h"
ALT_SCREEN_OFF = f"{CSI}?1049l"
CURSOR_HIDE = f"{CSI}?25l"
CURSOR_SHOW = f"{CSI}?25h"
CLEAR_SCREEN = f"{CSI}2J"
MOVE_TO = lambda row, col: f"{CSI}{row};{col}H"
BOLD = f"{CSI}1m"
DIM = f"{CSI}2m"
RED = f"{CSI}31m"
GREEN = f"{CSI}32m"
YELLOW = f"{CSI}33m"
CYAN = f"{CSI}36m"
RESET = f"{CSI}0m"
CLEAR_LINE = f"{CSI}2K"


def _get_terminal_size() -> tuple[int, int]:
    """Return (rows, cols) of the terminal."""
    try:
        size = os.get_terminal_size()
        return size.lines, size.columns
    except OSError:
        return 24, 80


class DictationUI:
    """Overlay UI for voice dictation.

    Displays a recording indicator, live transcription text, and
    keybinding hints. Runs on the alternate screen buffer.

    The UI is driven by the main thread's input loop, but transcript
    text is updated from background threads via set_transcript().
    """

    def __init__(
        self,
        error_message: Optional[str] = None,
        device_name: Optional[str] = None,
        status_fn: Optional[Callable[[], str]] = None,
    ):
        self._transcript: str = ""
        self._error: Optional[str] = error_message
        self._device_name: Optional[str] = device_name
        self._status_fn = status_fn
        self._lock = threading.Lock()
        self._start_time: float = 0.0
        self._needs_redraw = threading.Event()
        self._needs_redraw.set()

    def set_transcript(self, text: str) -> None:
        """Update the displayed transcript text (thread-safe)."""
        with self._lock:
            self._transcript = text
        self._needs_redraw.set()

    def set_error(self, message: str) -> None:
        """Display an error message (thread-safe)."""
        with self._lock:
            self._error = message
        self._needs_redraw.set()

    def run(self) -> tuple[UIResult, str]:
        """Run the overlay UI, blocking until the user accepts or cancels.

        Returns:
            A tuple of (UIResult, transcript_text).
        """
        self._start_time = time.monotonic()

        # Save terminal state and switch to alternate screen
        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)

        try:
            # Enter raw mode for keypress detection
            tty.setraw(fd)

            # Switch to alternate screen, hide cursor
            sys.stdout.write(ALT_SCREEN_ON + CURSOR_HIDE)
            sys.stdout.flush()

            return self._input_loop(fd)

        finally:
            # Restore everything
            sys.stdout.write(CURSOR_SHOW + ALT_SCREEN_OFF)
            sys.stdout.flush()
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

    def _input_loop(self, fd: int) -> tuple[UIResult, str]:
        """Main input loop: redraw UI and handle keypresses."""
        while True:
            self._render()

            # Wait for input with a timeout so we can update the timer
            ready, _, _ = select.select([fd], [], [], 0.25)

            if ready:
                key = os.read(fd, 16)

                if key == b"\r" or key == b"\n":
                    # Enter -- accept
                    with self._lock:
                        return UIResult.ACCEPT, self._transcript

                elif key == b"\x1b" or key == b"\x03":
                    # Escape or Ctrl+C -- cancel
                    return UIResult.CANCEL, ""

            # Always redraw for timer update
            self._needs_redraw.set()

    def _render(self) -> None:
        """Render the full overlay UI."""
        if not self._needs_redraw.is_set():
            return
        self._needs_redraw.clear()

        rows, cols = _get_terminal_size()
        elapsed = time.monotonic() - self._start_time
        minutes = int(elapsed) // 60
        seconds = int(elapsed) % 60

        # Build the frame
        output = []
        output.append(CLEAR_SCREEN)

        # -- Header (row 2) --
        header_left = f" {RED}{BOLD}● REC{RESET}  {DIM}{minutes:02d}:{seconds:02d}{RESET}"
        header_right = f"{DIM}flux-kitten{RESET} "
        output.append(MOVE_TO(2, 1))
        output.append(header_left)
        # Right-align the title (approximate, since ANSI codes have length)
        output.append(MOVE_TO(2, max(1, cols - 16)))
        output.append(header_right)

        # -- Divider (row 3) --
        output.append(MOVE_TO(3, 1))
        output.append(f"{DIM}{'─' * cols}{RESET}")

        # -- Error display --
        with self._lock:
            error = self._error
            transcript = self._transcript

        if error:
            output.append(MOVE_TO(5, 3))
            output.append(f"{RED}{BOLD}Error:{RESET} {RED}{error}{RESET}")
            output.append(MOVE_TO(7, 3))
            output.append(f"{DIM}Press Escape to close.{RESET}")
        else:
            # -- Transcript area (rows 5 to rows-4) --
            text_start_row = 5
            text_end_row = rows - 3
            available_rows = max(1, text_end_row - text_start_row)
            available_width = max(10, cols - 4)  # 2 char margin on each side

            if transcript:
                # Word-wrap the transcript
                lines = _word_wrap(transcript, available_width)
                # Show the most recent lines if there are too many
                if len(lines) > available_rows:
                    lines = lines[-available_rows:]

                for i, line in enumerate(lines):
                    output.append(MOVE_TO(text_start_row + i, 3))
                    output.append(line)
            else:
                # Placeholder
                output.append(MOVE_TO(text_start_row, 3))
                output.append(f"{DIM}Listening...{RESET}")
                if self._device_name:
                    output.append(MOVE_TO(text_start_row + 2, 3))
                    output.append(f"{DIM}Device: {self._device_name}{RESET}")

        # -- Status line (above footer) --
        if self._status_fn:
            try:
                status = self._status_fn()
                if status:
                    output.append(MOVE_TO(rows - 2, 3))
                    output.append(f"{DIM}{status}{RESET}")
            except Exception:
                pass

        # -- Footer (bottom rows) --
        output.append(MOVE_TO(rows - 1, 1))
        output.append(f"{DIM}{'─' * cols}{RESET}")
        output.append(MOVE_TO(rows, 1))
        footer = f" {GREEN}Enter{RESET} accept  {YELLOW}Esc{RESET} cancel"
        output.append(footer)

        sys.stdout.write("".join(output))
        sys.stdout.flush()


def _word_wrap(text: str, width: int) -> list[str]:
    """Simple word-wrap for display in the terminal."""
    words = text.split()
    if not words:
        return []

    lines = []
    current_line = ""

    for word in words:
        if not current_line:
            current_line = word
        elif len(current_line) + 1 + len(word) <= width:
            current_line += " " + word
        else:
            lines.append(current_line)
            current_line = word

    if current_line:
        lines.append(current_line)

    return lines
