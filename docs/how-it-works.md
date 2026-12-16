# How Skyfall works

[The two parts](#the-two-parts) · [One step](#one-step) · [What it can do](#what-it-can-do) · [Experimental](#experimental) · [Measurements](#measurements)

## The two parts

Two processes on the same computer talk over a local WebSocket:

- **Host**: captures the screen, performs mouse and keyboard actions, and shows a small floating window for commands, status and approvals. `host/` is the Mac app, in Swift. `desktop/` is the app for Windows and Linux, in Python and Qt.
- **Engine** (`engine/`, Python): runs the model, decides the next action, and checks it against a safety gate before the host performs it. The model runs on MLX on a Mac, and on [llama.cpp](https://github.com/ggml-org/llama.cpp) on Windows and Linux.

## One step

1. The host waits for the screen to stop changing and takes one picture.
2. The picture is made smaller and sent to the engine, over the local connection.
3. The model says in a sentence what it sees, then names one action, such as "click the Send button at this spot". Some replies hold a few small actions.
4. The safety check (`engine/skyfall_engine/safety.py`) lets the action through, asks you first, or refuses it.
5. The host does it, and the next step begins. The model keeps only the latest picture, plus the notes it took.

The loop is in `engine/skyfall_engine/loop.py`. It knows nothing about the model or the screen, so both can be replaced. The benchmark uses that: it runs the same loop on a web page.

- **Notes.** The model only sees the latest screenshot, so each time it scrolls it saves a note of what it read, and answers from its notes.
- **Loop guard.** Repeating the same action is flagged to the model, then blocked. If a task runs out of steps you get the notes gathered so far.
- **Run log.** `engine/runs/steps.jsonl` records each step's timing, action, stated reasoning and the final answer. It stays on your computer and never holds screenshots.

## What it can do

- **Voice.** Click the microphone in the Skyfall window and just talk: each thing you say is acted on when you pause, with a live transcript as you speak. Or hold the right Option key (right Ctrl on Windows and Linux) to talk. Speech is transcribed on your computer. Speaking during a task pauses it: say "stop" to end it, or say what to do differently.
- **One window that shows what matters now.** The squares of the logo are its status light: they wind while the model thinks, turn with each action and follow your voice as you speak. While Skyfall works you see the last step and the current one, or every step if you open the list. Drag the window anywhere, or shrink it to a small button; it remembers where you put it.
- **Pause and change course.** Press pause during a task, say what to do differently, and it goes on from there. A finished answer has a field for a follow-up, and the up arrow brings back earlier tasks. Skyfall keeps the last 20 on your computer; *Clear Recent Tasks* in the menu removes them.
- **Instant commands.** "Scroll down", "next tab", "zoom in", "press cmd+t" (or "ctrl+t"), "type hello", "open Safari" and "again" run in milliseconds without the model, through the same safety gate.
- **Three ways to work.** At the bottom of the Skyfall window: *Act for me* (default), *Ask before each step*, or *Guide me*, where Skyfall points at each step and you do the clicking.
- **Shows where it acts.** Two squares close in on each spot on screen, with a label. On a Mac, a light round the screen's edge shows that Skyfall is at work, blue while it acts and amber when it needs you (you can turn it off in the menu), and buttons and links are pressed through accessibility where possible, so your pointer stays where you left it. On Windows and Linux the pointer moves and clicks.
- **Writes on the screen.** Ask it to explain or label what is on screen ("explain each setting on this page") and it writes numbered notes beside each thing, in clear space it finds in the screenshot, with a line to what the note is about. Notes stay until your next task or *Clear Notes from the Screen* in the menu. On Windows and Linux the text is shown as a label on the thing itself for now.
- **Spoken answers** (off by default), read with the system's own voice.

## Experimental

- **Press controls by name (experimental, Mac, off by default).** Turn it on in the menu and Skyfall reads the buttons and fields of the front window through accessibility, numbers them, and lets the model say "press 12" instead of aiming at a picture. On a test page of 24 small icon-only buttons it took the model from 0 of 6 tasks to 2 of 6; on the twelve everyday tasks the score was unchanged and tasks took about a fifth more steps. Apps that expose little through accessibility (many Electron apps, Chrome) gain nothing.
- **Works in the background (experimental, Mac, off by default).** Turn on *Work in the Background* in the menu, give a task while the app to work in is in front, then switch to something else. Skyfall takes pictures of that one window even when it is covered, presses and types through accessibility, and sends any remaining clicks, keys and scrolling to that app alone, so your pointer and keyboard stay yours. Limits: the window must be on the current desktop and not minimised; no dragging, right-click or double-click; some apps (many Electron apps and games) ignore input while they are not in front. Not yet tried across a range of real apps.

## Measurements

### Whole tasks

Twelve small everyday tasks, such as filling in a form or finding a price, on web pages made for the test. Each is checked automatically: what counts is the state of the page at the end, not what the model says. One run per task on a base M5 with 16 GB, on 16 December 2026. The Holo run used a slightly older version of the loop.

| Model | Tasks passed | Said "done" when it was not | Time per step (median) |
|---|---|---|---|
| Qwen3.5 4B, llama.cpp | 12 of 12 | 0 | 4.6 s |
| Qwen3.5 4B, MLX (the default on a Mac) | 11 of 12 | 1 | 3.1 s |
| Holo3.1 4B, MLX | 10 of 12 | 1 | 3.3 s |

A second set of six tasks uses a toolbar of 24 small icon-only buttons. It is much harder: the model passes none by aiming at the picture, and 2 of 6 with *Press controls by name* turned on.

These pages are simpler than real apps, and twelve tasks is a small sample. Run it yourself:

```sh
cd engine
uv run --group bench playwright install chromium     # once
uv run --group bench python bench/tasks_eval.py --model mlx-community/Qwen3.5-4B-4bit
uv run --group bench python bench/tasks_eval.py --model mlx-community/Qwen3.5-4B-4bit --set dense --elements
```

On Windows and Linux, use `unsloth/Qwen3.5-4B-GGUF:Q4_K_M` as the model.

### Single clicks

Click accuracy on 60 macOS samples from [ScreenSpot-v2](https://huggingface.co/datasets/OS-Copilot/ScreenSpot-v2) (a click counts when it lands inside the target box). Time is for one click, model only. With 60 samples, differences of a few points are within noise.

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
