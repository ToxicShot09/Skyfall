# Install and set up

[Every system](#every-system) · [Mac](#mac) · [Windows](#windows) · [Linux](#linux) · [If something does not work](#if-something-does-not-work) · [Settings](#settings) · [Remove it](#remove-it)

## Every system

One command sets everything up: it installs [uv](https://docs.astral.sh/uv/) if it is missing, fetches the Python packages, builds or registers the app, and downloads the models (about 5 GB). It never asks for administrator rights and is safe to run again to update.

```sh
git clone https://github.com/ToxicShot09/skyfall.git && cd skyfall
./install.sh                                              # macOS and Linux
powershell -ExecutionPolicy Bypass -File install.ps1      # Windows
```

Or without cloning first (the repository goes into `~/.skyfall`):

```sh
curl -fsSL https://raw.githubusercontent.com/ToxicShot09/skyfall/main/install.sh | bash     # macOS and Linux
irm https://raw.githubusercontent.com/ToxicShot09/skyfall/main/install.ps1 | iex            # Windows
```

Set `SKYFALL_SKIP_MODELS=1` to leave the model download to the first launch. The sections below say what each system needs and what the installer does there.

## Mac

Requirements: an Apple Silicon Mac with 16 GB or more, macOS 14 or later, and Xcode Command Line Tools (the installer offers to install them).

`install.sh` builds `Skyfall.app`, signs it with a local identity it creates in your login keychain, and puts it in `/Applications`. To do the same by hand:

```sh
cd engine && uv sync && cd ..
scripts/make_app.sh
open dist/Skyfall.app
```

The first launch asks for two permissions in System Settings, under Privacy & Security: **Screen Recording** and **Accessibility**. The Skyfall window lists both, with a button that opens the right page, and ticks each one off as you turn it on. If one still shows as off afterwards, choose *Reopen Skyfall* there.

macOS ties those grants to the app's signature, and a plain rebuild changes it. To keep the grants across rebuilds, run `scripts/make_signing_identity.sh` once; it creates a self-signed identity in your login keychain, and `make_app.sh` then signs with it automatically.

Type a task into the Skyfall window and press Return, or hold the right Option key and speak (macOS asks for the microphone the first time). **Press Esc twice to stop at any time.** You can also hold the right Option key and say "stop". With Bluetooth headphones connected, Skyfall still listens through the Mac's own microphone, because a headset's microphone sends telephone-quality sound that is transcribed badly.

Shift+Option+Space opens Skyfall from any app, ready to type in, and puts it away again.

## Windows

Requirements: Windows 10 (version 2004) or later on x64 or ARM64, 16 GB of memory, and git (`winget install Git.Git`) if you use the one-line install. A graphics card with a current driver makes it much faster: llama.cpp uses it through Vulkan, and falls back to the processor without one.

`install.ps1` runs `scripts\setup_windows.ps1` and then downloads the models. The setup script installs the Python packages and a fixed, checksum-verified build of llama.cpp, and adds **Skyfall** to the Start menu. It needs no administrator rights.

Type a task and press Enter, or hold the right Ctrl key and speak. **Press Esc twice to stop at any time.** Ctrl+Alt+Space opens Skyfall from any app.

Windows does not let Skyfall click or type in an app that runs as administrator.

## Linux

Requirements: x86-64 with glibc 2.35 or later (Ubuntu 22.04, Debian 12, Fedora 36), or ARM64 with glibc 2.39 or later (Ubuntu 24.04); 16 GB of memory. A graphics card with a Vulkan driver makes it much faster.

`install.sh` runs `scripts/setup_linux.sh` and then downloads the models. If system packages are missing, the script prints the command that installs them and stops. It never uses `sudo` itself. Install them and run `install.sh` again. Afterwards **Skyfall** is in your app menu.

What works depends on your session (`echo $XDG_SESSION_TYPE`):

| | X11 | Wayland: GNOME, KDE Plasma |
|---|---|---|
| Permission | none needed | a system dialog, the first time: choose your screen and allow remote interaction |
| Stop a task | Esc twice | the Stop button, or a shortcut (Ctrl+Alt+. unless you change it) where the desktop supports app shortcuts |
| Hold to talk | right Ctrl | a shortcut (Ctrl+Alt+Space unless you change it), where supported |
| Open Skyfall from any app | Ctrl+Alt+Space | a shortcut (Ctrl+Alt+/ unless you change it), where supported |
| Outlines and names of the real buttons | yes | no: Wayland does not tell apps where windows are |
| `SKYFALL_STOP_ON_INPUT` | yes | no |

Other Wayland desktops, such as Sway and Hyprland, mostly lack the remote control portal that Skyfall needs. Use an X11 session there.

On Linux the Skyfall window disappears for a moment at each step, because it has to be out of the picture when the model looks at the screen.

On a distribution the script does not know, install these yourself. The names are the Ubuntu ones:

- Every session: `libxcb-cursor0 libportaudio2 libvulkan1 speech-dispatcher at-spi2-core`
- X11: `xdotool`
- Wayland: `gstreamer1.0-tools gstreamer1.0-pipewire gstreamer1.0-plugins-base`

## If something does not work

On Windows and Linux, this says what works on your computer and what is missing. It looks at the screen once and does not click or type:

```sh
desktop/.venv/bin/python -m skyfall_desktop --check          # Linux
desktop\.venv\Scripts\python.exe -m skyfall_desktop --check   # Windows
```

The engine's log is `~/Library/Logs/Skyfall/engine.log` on a Mac, `%LOCALAPPDATA%\Skyfall\Logs\engine.log` on Windows, and `~/.local/state/skyfall/engine.log` on Linux. Please include both when you report a problem. Read the log first: it may include text from your tasks.

Then [open an issue](https://github.com/ToxicShot09/skyfall/issues/new/choose).

## Settings

Settings are environment variables: `SKYFALL_MODEL` (an MLX model id, a GGUF repository such as `owner/name-GGUF:Q4_K_M`, or `mock` for a scripted run with no model), `SKYFALL_FRAME_WIDTH` (default 1280), `SKYFALL_THINKING=1` (let the model reason before each action; slower), `SKYFALL_VOICE_MODEL` (speech-to-text model; empty turns voice off), `SKYFALL_STOP_ON_INPUT=1` (stop a task as soon as you touch the mouse or keyboard; off by default).

On Windows and Linux there are two more: `SKYFALL_TALK_KEY` (`ctrl_r`, `alt_r`, `menu`, `f8`, `f9` or `f10`, for keyboards without a right Ctrl key) and `SKYFALL_LLAMA_SERVER` (the path of your own build of `llama-server`, for example one made for CUDA).

## Remove it

Delete the app (`/Applications/Skyfall.app` on a Mac, or the Skyfall entry in the Start menu or app menu) and the folder Skyfall was installed in, which is `~/.skyfall` unless you chose another. The models are in the shared Hugging Face folder, `~/.cache/huggingface/hub`, in folders named after Qwen, Holo and Parakeet. Other programs may use that folder too.
