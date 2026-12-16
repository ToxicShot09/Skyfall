<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/skyfall-mark-white.svg">
  <img src="assets/skyfall-mark.svg" width="112" height="112" alt="">
</picture>

# Skyfall

Tell your computer what to do and watch it happen, using only open-weight models that run on the computer itself. Nothing on your screen leaves the machine. For macOS, Windows and Linux.

Skyfall is an open take on the idea behind OpenAI's Skydive: a model that watches the screen and operates the computer for you. It is an independent project and is not affiliated with OpenAI.

```sh
git clone https://github.com/ToxicShot09/skyfall.git && cd skyfall && ./install.sh
```

That is the whole setup on macOS and Linux ([Windows and details](#install)). No account, no API key, no separate model server.

## Why Skyfall

- **Private by construction.** The model, the speech recognition and the run log are all on your computer. There is no cloud mode to turn off.
- **Nothing else to set up.** The model is built in and downloaded by the installer. You do not need to run a model server yourself or bring a key.
- **Runs on an ordinary computer.** Everything is tuned for a 4B model that fits in 16 GB of memory, with guards for the mistakes small models make: saying "done" too early, typing into the wrong place, going round in circles.
- **Measured in the open.** The benchmarks are in the repository and run on your own machine. The numbers below include the failures.

It is slower and less capable than a cloud agent running a far larger model, and it says so. The aim is the best computer-use agent you can run entirely on your own machine.

**Status: early.** It works end to end on a live desktop, by typed or spoken command, at about 3.7 s per step on a base M5. Short tasks that fit on a page or two usually finish; long multi-page tasks often do not, because the 4B model plans poorly over many steps.

**Windows and Linux support is new.** It has automated tests but has not yet been used or measured on a range of real machines. All the numbers below are from a Mac. [Please report what you find](#if-something-does-not-work).

## How it works

Two processes on the same computer talk over a local WebSocket:

- **Host**: captures the screen, performs mouse and keyboard actions, and shows a small floating window for commands, status and approvals. `host/` is the Mac app, in Swift. `desktop/` is the app for Windows and Linux, in Python and Qt.
- **Engine** (`engine/`, Python): runs the model, decides the next action, and checks it against a safety gate before the host performs it. The model runs on MLX on a Mac, and on [llama.cpp](https://github.com/ggml-org/llama.cpp) on Windows and Linux.

Each step, the host waits for the screen to stop changing, sends one downscaled frame, and the engine replies with one action.

- **Voice.** Click the microphone in the Skyfall window and just talk: each thing you say is acted on when you pause, with a live transcript as you speak. Or hold the right Option key (right Ctrl on Windows and Linux) to talk. Speech is transcribed on your computer. Speaking during a task pauses it: say "stop" to end it, or say what to do differently.
- **One window that shows what matters now.** The squares of the logo are its status light: they wind while the model thinks, turn with each action and follow your voice as you speak. While Skyfall works you see the last step and the current one, or every step if you open the list. Drag the window anywhere, or shrink it to a small button; it remembers where you put it.
- **Pause and change course.** Press pause during a task, say what to do differently, and it goes on from there. A finished answer has a field for a follow-up, and the up arrow brings back earlier tasks. Skyfall keeps the last 20 on your computer; *Clear Recent Tasks* in the menu removes them.
- **Instant commands.** "Scroll down", "next tab", "zoom in", "press cmd+t" (or "ctrl+t"), "type hello", "open Safari" and "again" run in milliseconds without the model, through the same safety gate.
- **Three ways to work.** At the bottom of the Skyfall window: *Act for me* (default), *Ask before each step*, or *Guide me*, where Skyfall points at each step and you do the clicking.
- **Shows where it acts.** Two squares close in on each spot on screen, with a label. On a Mac, a light round the screen's edge shows that Skyfall is at work, blue while it acts and amber when it needs you (you can turn it off in the menu), and buttons and links are pressed through accessibility where possible, so your pointer stays where you left it. On Windows and Linux the pointer moves and clicks.
- **Writes on the screen.** Ask it to explain or label what is on screen ("explain each setting on this page") and it writes numbered notes beside each thing, in clear space it finds in the screenshot, with a line to what the note is about. Notes stay until your next task or *Clear Notes from the Screen* in the menu. On Windows and Linux the text is shown as a label on the thing itself for now.
- **Press controls by name (experimental, Mac, off by default).** Turn it on in the menu and Skyfall reads the buttons and fields of the front window through accessibility, numbers them, and lets the model say "press 12" instead of aiming at a picture. On a test page of 24 small icon-only buttons it took the model from 0 of 6 tasks to 2 of 6; on the twelve everyday tasks the score was unchanged and tasks took about a fifth more steps. Apps that expose little through accessibility (many Electron apps, Chrome) gain nothing.
- **Spoken answers** (off by default), read with the system's own voice.
- **Works in the background (experimental, Mac, off by default).** Turn on *Work in the Background* in the menu, give a task while the app to work in is in front, then switch to something else. Skyfall takes pictures of that one window even when it is covered, presses and types through accessibility, and sends any remaining clicks, keys and scrolling to that app alone, so your pointer and keyboard stay yours. Limits: the window must be on the current desktop and not minimised; no dragging, right-click or double-click; some apps (many Electron apps and games) ignore input while they are not in front. Not yet tried across a range of real apps.
- **Notes.** The model only sees the latest screenshot, so each time it scrolls it saves a note of what it read, and answers from its notes.
- **Loop guard.** Repeating the same action is flagged to the model, then blocked. If a task runs out of steps you get the notes gathered so far.
- **Run log.** `engine/runs/steps.jsonl` records each step's timing, action, stated reasoning and the final answer. It stays on your computer and never holds screenshots.

## Measured on a base Apple M5, 16 GB

**Whole tasks.** Twelve everyday tasks on test pages in a hidden browser (fill a form, change settings, find and delete a file, check out a basket and so on), each checked against the page's real state, not the model's word. One run each, so a difference of a task or two is within noise.

| Model | Runs on | Tasks finished | Said "done" when it was not | Time per step (median) |
|---|---|---|---|---|
| Qwen3.5 4B, 4-bit (the default) | MLX | 11 of 12 | 1 | 3.1 s |
| Qwen3.5 4B, 4-bit | llama.cpp | 12 of 12 | 0 | 4.6 s |
| Holo3.1 4B, 4-bit | MLX | 10 of 12 | 1 | 3.3 s (on an earlier version of the loop) |

Reproduce with `uv run python bench/tasks_eval.py --model mlx-community/Qwen3.5-4B-4bit` in `engine/` ([details](CONTRIBUTING.md#measuring)). Real desktops are harder than these pages: expect lower success there, most of all on long tasks.

**Single clicks.** Click accuracy on 60 macOS samples from [ScreenSpot-v2](https://huggingface.co/datasets/OS-Copilot/ScreenSpot-v2) (a click counts when it lands inside the target box). Time is for one click, model only. With 60 samples, differences of a few points are within noise.

| Model | Screenshot width | Accuracy | Time per click (median) | Memory |
|---|---|---|---|---|
| Holo3.1 4B, 4-bit | 1280 | 100% | 1.81 s | 4.6 GB |
| Holo3.1 4B, 4-bit | 1024 | 90% | 1.26 s | 4.4 GB |
| Holo3.1 0.8B, 4-bit | 1280 | 87% | 0.46 s | 1.9 GB |
| Holo3.1 0.8B, 4-bit | 1024 | 88% | 0.32 s | 1.8 GB |

A full agent step is slower than a single click, because the prompt also carries the tool definitions and the model states its reasoning. On a live desktop the 4B model takes about 3.7 s per step (median over one 15-step run): roughly 0.5 s waiting for the screen to settle, 1.7 s reading the prompt and 1.5 s writing the action. The 0.8B model is about three times faster but plans poorly, so the 4B is the default. Reproduce with:

```sh
cd engine
uv run python bench/grounding_eval.py --model mlx-community/Holo-3.1-4B-4bit --widths 1024,1280 --n 60
```

Two things keep a step short. The fixed start of the prompt (about 1,700 tokens of instructions and tool definitions) is read once at load and reused, which the MLX library's own cache cannot do when a screenshot follows. On Windows and Linux, llama.cpp's cache does the same. And the model's reasoning is capped at a sentence, after which it must act.

## Install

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

## Run it on a Mac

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

## Run it on Windows

Requirements: Windows 10 (version 2004) or later on x64 or ARM64, 16 GB of memory, and git (`winget install Git.Git`) if you use the one-line install. A graphics card with a current driver makes it much faster: llama.cpp uses it through Vulkan, and falls back to the processor without one.

`install.ps1` runs `scripts\setup_windows.ps1` and then downloads the models. The setup script installs the Python packages and a fixed, checksum-verified build of llama.cpp, and adds **Skyfall** to the Start menu. It needs no administrator rights.

Type a task and press Enter, or hold the right Ctrl key and speak. **Press Esc twice to stop at any time.** Ctrl+Alt+Space opens Skyfall from any app.

Windows does not let Skyfall click or type in an app that runs as administrator.

## Run it on Linux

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

## If something does not work

On Windows and Linux, this says what works on your computer and what is missing. It looks at the screen once and does not click or type:

```sh
desktop/.venv/bin/python -m skyfall_desktop --check          # Linux
desktop\.venv\Scripts\python.exe -m skyfall_desktop --check   # Windows
```

The engine's log is `~/Library/Logs/Skyfall/engine.log` on a Mac, `%LOCALAPPDATA%\Skyfall\Logs\engine.log` on Windows, and `~/.local/state/skyfall/engine.log` on Linux. Please include both when you report a problem. Read the log first: it may include text from your tasks.

## Settings

Settings are environment variables: `SKYFALL_MODEL` (an MLX model id, a GGUF repository such as `owner/name-GGUF:Q4_K_M`, or `mock` for a scripted run with no model), `SKYFALL_FRAME_WIDTH` (default 1280), `SKYFALL_THINKING=1` (let the model reason before each action; slower), `SKYFALL_VOICE_MODEL` (speech-to-text model; empty turns voice off), `SKYFALL_STOP_ON_INPUT=1` (stop a task as soon as you touch the mouse or keyboard; off by default).

On Windows and Linux there are two more: `SKYFALL_TALK_KEY` (`ctrl_r`, `alt_r`, `menu`, `f8`, `f9` or `f10`, for keyboards without a right Ctrl key) and `SKYFALL_LLAMA_SERVER` (the path of your own build of `llama-server`, for example one made for CUDA).

## Safety

Skyfall controls your real mouse and keyboard. Treat it as experimental.

- Actions that look irreversible or outward-facing (targets that mention send, delete, buy and similar; shortcuts such as Cmd+Q or Alt+F4; typed shell commands such as `sudo`, `rm -` or `Remove-Item`) wait for you to approve them in the Skyfall window.
- Skyfall refuses to act inside password managers. On Wayland this relies on the password manager reporting itself to the accessibility service, and not all of them do.
- The gate is a keyword check on what the model says it is doing. It will miss things. Do not leave Skyfall running unattended, and avoid using it with sensitive accounts open.
- A model that reads the screen can be misled by text on the screen.

## Models and licences

| Role | Model | Licence |
|---|---|---|
| Computer use, the default | [Qwen3.5 4B](https://huggingface.co/Qwen/Qwen3.5-4B) by Alibaba, [MLX 4-bit build](https://huggingface.co/mlx-community/Qwen3.5-4B-4bit) on a Mac, [GGUF 4-bit build](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF) elsewhere | Apache-2.0 |
| Computer use, better at small icons: in the menu on a Mac, with `SKYFALL_MODEL` elsewhere | [Holo3.1 4B](https://huggingface.co/Hcompany/Holo-3.1-4B) by H Company, [MLX 4-bit build](https://huggingface.co/mlx-community/Holo-3.1-4B-4bit) on a Mac, [GGUF 4-bit build](https://huggingface.co/mradermacher/Holo-3.1-4B-GGUF) elsewhere | Apache-2.0 |
| Speech to text | Parakeet TDT 0.6B v3 by NVIDIA, [MLX build](https://huggingface.co/mlx-community/parakeet-tdt-0.6b-v3) on a Mac, [ONNX build](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx) elsewhere | CC-BY-4.0 |

Skyfall's own code is Apache-2.0. llama.cpp, which the setup scripts download for Windows and Linux, is MIT.

## Roadmap

1. Success rate and speed measured on real desktops, not only on test pages, and on Windows and Linux hardware.
2. Better planning over long, multi-page tasks.
3. Voice that ignores background speech and audio from the computer itself.
4. An option for larger models on computers with more memory.
5. Background work and pressing controls by name on Windows and Linux.

## Contributing

Help is welcome, and most of it needs no special hardware or machine-learning background. The most useful things right now:

- **Run it and tell us how it went**, most of all on Windows and Linux: there is a two-minute [form](https://github.com/ToxicShot09/skyfall/issues/new/choose) for that.
- **Send a task that failed**, with its run log.
- **Run the benchmark on your hardware**, or with another open model.
- **Pick up a [`good first issue`](https://github.com/ToxicShot09/skyfall/labels/good%20first%20issue).**

[CONTRIBUTING.md](CONTRIBUTING.md) has the setup (one script runs every test), a map of the code, and what a pull request needs.

## Tests

```sh
cd engine && uv run pytest
cd desktop && uv run pytest     # works on every system, a Mac included
```

Two more sets are off by default. `SKYFALL_LIVE_TESTS=1` in `desktop/` really clicks and types for a few seconds, on Windows or Linux with X11. `SKYFALL_MODEL_TESTS=1` in `engine/` runs two steps with the real model. `.github/workflows/test.yml` runs the first on every push, and the second when you start it by hand with *real_model* ticked.
