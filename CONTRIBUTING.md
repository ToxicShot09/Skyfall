# Contributing to Skyfall

Thank you for helping. Skyfall is early, and most of what it needs is not hard: reports from real computers, measurements, and small fixes. You do not need a large machine or a background in machine learning for most of it.

## Ways to help, smallest first

1. **Tell us whether it ran on your computer.** Use the ["It ran on my computer" form](https://github.com/ToxicShot09/skyfall/issues/new?template=2-ran-on-my-computer.yml), even if everything worked. Windows and Linux have had very little real use, so every report counts.
2. **Report a task that went wrong.** Use the [bug form](https://github.com/ToxicShot09/skyfall/issues/new?template=1-bug.yml) and attach the lines for that task from the run log (see below). A failed task with its log is the most useful thing you can send.
3. **Run the benchmark on your hardware** and post the numbers. See [Measuring](#measuring).
4. **Pick an issue.** Ones labelled [`good first issue`](https://github.com/ToxicShot09/skyfall/labels/good%20first%20issue) are small and self-contained; [`help wanted`](https://github.com/ToxicShot09/skyfall/labels/help%20wanted) are larger. Say on the issue that you are taking it, so two people don't do the same work.
5. **Bring an idea.** Open a [discussion](https://github.com/ToxicShot09/skyfall/discussions) or an issue first for anything bigger than a small fix, so nobody builds something that cannot be merged.

## Set up

You need [uv](https://docs.astral.sh/uv/) and git. On a Mac you also need the Xcode Command Line Tools (`xcode-select --install`); full Xcode is not required.

```sh
git clone https://github.com/ToxicShot09/skyfall.git && cd skyfall
scripts/test.sh          # installs what the tests need, then runs every test that applies to your system
```

None of the tests download a model or touch your mouse and keyboard. They take about a minute.

On Windows, run the equivalent from PowerShell:

```powershell
.\scripts\test.ps1
```

Both runners stop if a test suite fails.

## Run it from your copy

Set it up for your system first: [Mac, Windows or Linux](docs/install.md).

**Without a model.** `mock` plays a short fixed script instead: it opens an app by typing its name. It really presses keys, so let go of the keyboard.

```sh
SKYFALL_MODEL=mock dist/Skyfall.app/Contents/MacOS/Skyfall              # Mac
SKYFALL_MODEL=mock desktop/.venv/bin/python -m skyfall_desktop          # Linux
```

```powershell
$env:SKYFALL_MODEL = "mock"; desktop\.venv\Scripts\python.exe -m skyfall_desktop     # Windows
```

**With the real model,** leave out `SKYFALL_MODEL`. The first start downloads about 5 GB.

**On a Mac,** run `scripts/make_signing_identity.sh` once. Without it, macOS forgets the Screen Recording and Accessibility permissions each time you rebuild.

**Two sets of tests are off by default.** `SKYFALL_LIVE_TESTS=1 uv run pytest tests/test_live.py` in `desktop/` really clicks and types for a few seconds, on Windows or on Linux with X11; GitHub runs it on every pull request. `SKYFALL_MODEL_TESTS=1 uv run pytest tests/test_real_model.py` in `engine/` runs two steps with the real model.

## Where things are

| Folder | What it is | Language |
|---|---|---|
| `engine/` | The brain: runs the model, decides each action, checks it for safety. The same on every system. | Python |
| `host/` | The Mac app: screen capture, mouse and keyboard, the floating window. | Swift |
| `desktop/` | The Windows and Linux app, doing the same job as `host/`. | Python, Qt |
| `engine/bench/` | Benchmarks, and the test pages they run on. | Python |
| `scripts/`, `install.sh`, `install.ps1` | Building and installing. | Shell, PowerShell |
| `site/` | The landing page. | HTML |

[How Skyfall works](docs/how-it-works.md) explains a step from start to finish. The app and the engine are separate programs that talk over a local WebSocket. The messages are listed at the top of [`engine/skyfall_engine/server.py`](engine/skyfall_engine/server.py). Inside the engine:

- [`loop.py`](engine/skyfall_engine/loop.py) is the agent loop: look, decide, act, repeat, with the guards against loops and false "done".
- [`adapters/holo.py`](engine/skyfall_engine/adapters/holo.py) holds the prompt, the tools the model can call, and the parsing of its replies.
- [`policy.py`](engine/skyfall_engine/policy.py) runs a model on MLX; [`llama_backend.py`](engine/skyfall_engine/llama_backend.py) runs one on llama.cpp.
- [`safety.py`](engine/skyfall_engine/safety.py) decides what needs your approval and what is refused.
- [`platforms.py`](engine/skyfall_engine/platforms.py) holds what differs between macOS, Windows and Linux.

Good small changes to learn the code with:

- **A short command** that runs without the model: add it to the lists in `platforms.py`, and a test to `tests/test_instant.py`.
- **A word the safety check should stop at:** add it in `safety.py`, and a test to `tests/test_safety.py`.
- **A benchmark task:** add it to `TASKS` in `bench/tasks_eval.py`, with a check on how the page must look at the end.

## Making a change

- **Add a test with it.** Tests live beside the code in `engine/tests/` and `desktop/tests/`. Many loop tests replay something a real run did wrong; if you fix a failure you saw, turn it into a test the same way.
- **Run `scripts/test.sh` (or `scripts/test.ps1` on Windows) before you open a pull request.** The same tests run on macOS, Windows and Linux for every pull request. On your first one, a maintainer has to start them.
- **If you change the prompt, a tool description or the loop, run the task benchmark before and after** and put both results in the pull request. Small models react to wording in ways that are hard to predict, and a change that fixes one task often breaks another.
- **Say what you could not test.** A change to the Windows app made on a Mac is welcome; say so, and someone with that system can try it.
- **Keep pull requests small.** One change each. A fix and a refactor are two pull requests.
- **Write comments that say why**, in plain words. Match the style of the code around you.
- **AI tools are fine.** You must have run the change yourself and be able to explain it.

Things we will not merge: anything that sends screen contents, audio or tasks off the computer by default; weakening the safety gate without a discussion first; screenshots or logs of a real person's screen; models whose licence does not allow redistribution and commercial use.

## Measuring

Two benchmarks are in `engine/bench/`. Both run on your computer and need the model (about 3 GB, downloaded on first use). Close Skyfall first, or the timings will be off.

```sh
cd engine
uv run --group bench playwright install chromium        # once

# 12 everyday tasks and 6 dense-toolbar tasks on test pages, in a hidden browser
uv run --group bench python bench/tasks_eval.py --model mlx-community/Qwen3.5-4B-4bit --set all --out bench/results/mine.json     # Mac
uv run --group bench python bench/tasks_eval.py --model unsloth/Qwen3.5-4B-GGUF:Q4_K_M --set all --out bench/results/mine.json     # Windows, Linux

# click accuracy on 60 real screenshots
uv run python bench/grounding_eval.py --model mlx-community/Qwen3.5-4B-4bit --widths 1280 --n 60
```

The scores to beat are in [Measurements](docs/how-it-works.md#measurements). When you post numbers, include the computer (chip, memory), the system, and the model. One run is one sample: differences of a task or two are within noise.

**Trying another model** is a good contribution. Any MLX vision model id or GGUF repository can be passed as `--model` or `SKYFALL_MODEL`. If it needs a different prompt or reply format, that goes in a new file in `engine/skyfall_engine/adapters/`.

## The run log

Each task writes its steps to `engine/runs/steps.jsonl`: the action, the model's stated reasoning, timings and the answer. It never holds screenshots, but it does hold the text of your tasks and of what was typed, so read it before you share it and cut out anything private.

## Where it is going

1. Success rate and speed measured on real desktops, not only on test pages, and on Windows and Linux hardware.
2. Better planning over long, multi-page tasks.
3. Voice that ignores background speech and audio from the computer itself.
4. An option for larger models on computers with more memory.
5. Background work and pressing controls by name on Windows and Linux.

## Licence

Skyfall is Apache-2.0. By contributing you agree that your contribution is under the same licence. Do not paste in code you do not have the right to contribute.

Please also read the [code of conduct](CODE_OF_CONDUCT.md). To report a security problem, see [SECURITY.md](SECURITY.md) rather than opening a public issue.
