# flux-kitten

Push-to-talk voice dictation for the [kitty
terminal](https://sw.kovidgoyal.net/kitty/), powered by
[Deepgram](https://deepgram.com).

Press a keyboard shortcut, speak into your microphone, and the transcription is
typed into your active terminal window -- works with your shell, vim, or any
program running in kitty.

## How it works

1. You press a keyboard shortcut (e.g. `ctrl+shift+d`)
2. An overlay appears showing a recording indicator and live transcription
3. Audio streams in real-time to Deepgram's Listen v2 API (`flux-general-en` model)
4. Press **Enter** to accept -- the transcription is injected as typed text
5. Press **Escape** to cancel

## Prerequisites

- [kitty](https://sw.kovidgoyal.net/kitty/) terminal (any recent version)
- Python 3.8+
- A working microphone
- [PortAudio](http://www.portaudio.com/) system library
- A [Deepgram](https://deepgram.com) API key

### Installing PortAudio

```bash
# Debian / Ubuntu
sudo apt install portaudio19-dev

# Fedora
sudo dnf install portaudio-devel

# macOS
brew install portaudio

# NixOS / Nix
nix-env -iA nixpkgs.portaudio
```

## Installation

Kitty runs custom kittens inside its own embedded Python interpreter, which
doesn't have access to system-installed packages or virtualenvs. To work
around this, flux-kitten **auto-activates a `.venv` virtualenv** in its
own directory at startup.

```bash
# Clone the repository
git clone https://github.com/jhillyerd/flux-kitten.git
cd flux-kitten

# Create a virtualenv and install dependencies
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

That's it. The kitten will detect the `.venv` directory and add its
site-packages to kitty's Python at runtime. You do **not** need to activate
the venv yourself -- just make sure it exists in the same directory as
`dictation.py`.

## Configuration

### 1. Set your Deepgram API key

Create (or edit) `~/.config/kitty/flux-kitten.conf`.
See `flux-kitten.conf` in this repo for an annotated example.

```ini
deepgram_api_key = YOUR_API_KEY_HERE
```

Or set the environment variable:

```bash
export DEEPGRAM_API_KEY=your_key_here
```

### 2. Add the keyboard shortcut to kitty.conf

Add this line to `~/.config/kitty/kitty.conf`:

```
map ctrl+shift+d kitten /absolute/path/to/flux-kitten/dictation.py
```

Then reload kitty's config (`ctrl+shift+f5`) or restart kitty.

### Full configuration reference

All settings in `~/.config/kitty/flux-kitten.conf`:

| Setting | Default | Description |
|---------|---------|-------------|
| `deepgram_api_key` | *(env var)* | Your Deepgram API key |
| `model` | `flux-general-en` | Deepgram model for transcription |
| `language` | `en` | BCP-47 language code |
| `encoding` | `linear16` | Audio encoding format |
| `sample_rate` | `16000` | Audio sample rate in Hz |
| `channels` | `1` | Audio channels (1=mono, 2=stereo) |
| `audio_device` | *(default input)* | Name of audio input device (see `wpctl status`) |

See `flux-kitten.conf` in this repo for an annotated example.

## Usage

1. Press your configured shortcut (default: `ctrl+shift+d`)
2. The overlay appears with a red recording indicator and timer
3. Speak -- you'll see live transcription as you talk
4. Press **Enter** to accept the transcription (typed into your terminal)
5. Press **Escape** or **Ctrl+C** to cancel

## Development

```bash
# Create a virtual environment
python -m venv .venv
source .venv/bin/activate

# Install dev dependencies
pip install -e ".[dev]"

# Run tests
pytest -v
```

## Troubleshooting

### "No Deepgram API key configured"
Set `deepgram_api_key` in `~/.config/kitty/flux-kitten.conf` or export the
`DEEPGRAM_API_KEY` environment variable.

### "Could not open microphone"
- Check that a microphone is connected and not muted
- Verify PortAudio is installed (`portaudio19-dev` on Debian/Ubuntu)
- Check that your user has permission to access audio devices

### Using the wrong audio input device
Set `audio_device` in `~/.config/kitty/flux-kitten.conf` to the name of your
desired input device.

To list available input devices, run: `wpctl status` (look under Audio > Sources)

### "Deepgram connection failed"
- Verify your API key is valid
- Check your internet connection
- Ensure your Deepgram account has available credits

### The overlay doesn't appear
- Make sure the path in `kitty.conf` is absolute
- Reload kitty config with `ctrl+shift+f5`
- Check kitty's debug output for errors (`kitty --debug-keyboard`)

### ModuleNotFoundError for deepgram or pyaudio
The `.venv` directory must exist in the same directory as `dictation.py`.
Re-run the installation steps:
```bash
cd /path/to/flux-kitten
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### Text is inserted but looks wrong
The transcription is sent via kitty's `send-text` remote control, which types it
as if you pressed the keys. If you're in a mode that interprets keystrokes
specially (e.g. vim normal mode), you may want to enter insert mode first.

## License

MIT
