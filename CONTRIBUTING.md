# Contributing to Skyfall

Thank you for helping. Skyfall is early, and most of what it needs is not hard: reports from real computers, measurements, and small fixes. You do not need a large machine or a background in machine learning for most of it.

## Ways to help, smallest first

1. **Tell us whether it ran on your computer.** Use the "It ran on my computer" issue form, even if everything worked. Windows and Linux have had very little real use, so every report counts.
2. **Report a task that went wrong.** Use the bug form and attach the lines for that task from the run log (see below). A failed task with its log is the most useful thing you can send.
3. **Run the benchmark on your hardware** and post the numbers. See [Measuring](#measuring).
4. **Pick an issue.** Ones labelled [`good first issue`](https://github.com/ToxicShot09/skyfall/labels/good%20first%20issue) are small and self-contained; [`help wanted`](https://github.com/ToxicShot09/skyfall/labels/help%20wanted) are larger.
5. **Bring an idea.** Open a discussion or an issue first for anything bigger than a small fix, so nobody builds something that cannot be merged.

## Set up

You need [uv](https://docs.astral.sh/uv/) and git. On a Mac you also need the Xcode Command Line Tools (`xcode-select --install`); full Xcode is not required.

```sh
git clone https://github.com/ToxicShot09/skyfall.git && cd skyfall
scripts/test.sh          # installs what the tests need, then runs every test that applies to your system
```

None of the tests download a model or touch your mouse and keyboard. They take about a minute.

To run the app from your checkout, follow the section for your system in the [README](README.md). To work on the engine alone, without any model, start it with the scripted stand-in: `SKYFALL_MODEL=mock`.

## Where things are

| Folder | What it is | Language |
|---|---|---|
| `engine/` | The brain: runs the model, decides each action, checks it for safety. The same on every system. | Python |
| `host/` | The Mac app: screen capture, mouse and keyboard, the floating window. | Swift |
| `desktop/` | The Windows and Linux app, doing the same job as `host/`. | Python, Qt |
| `engine/bench/` | Benchmarks, and the test pages they run on. | Python |
| `scripts/`, `install.sh`, `install.ps1` | Building and installing. | Shell, PowerShell |
| `site/` | The landing page. | HTML |

The app and the engine are separate programs that talk over a local WebSocket. The messages are listed at the top of [`engine/skyfall_engine/server.py`](engine/skyfall_engine/server.py). Inside the engine:

- [`loop.py`](engine/skyfall_engine/loop.py) is the agent loop: look, decide, act, repeat, with the guards against loops and false "done".
- [`adapters/holo.py`](engine/skyfall_engine/adapters/holo.py) holds the prompt, the tools the model can call, and the parsing of its replies.
- [`policy.py`](engine/skyfall_engine/policy.py) runs a model on MLX; [`llama_backend.py`](engine/skyfall_engine/llama_backend.py) runs one on llama.cpp.
- [`safety.py`](engine/skyfall_engine/safety.py) decides what needs your approval and what is refused.
- [`platforms.py`](engine/skyfall_engine/platforms.py) holds what differs between macOS, Windows and Linux.

## Making a change

- **Add a test with it.** Tests live beside the code in `engine/tests/` and `desktop/tests/`. Many loop tests replay something a real run did wrong; if you fix a failure you saw, turn it into a test the same way.
- **Run `scripts/test.sh` before you open a pull request.** The same tests run on macOS, Windows and Linux for every pull request.
- **If you change the prompt, a tool description or the loop, run the task benchmark before and after** and put both results in the pull request. Small models react to wording in ways that are hard to predict, and a change that fixes one task often breaks another.
- **Say what you could not test.** A change to the Windows app made on a Mac is welcome; say so, and someone with that system can try it.
- **Keep pull requests small.** One change each. A fix and a refactor are two pull requests.
- **Write comments that say why**, in plain words. Match the style of the code around you.

Things we will not merge: anything that sends screen contents, audio or tasks off the computer by default; weakening the safety gate without a discussion first; models whose licence does not allow redistribution and commercial use.

## Measuring

Two benchmarks are in `engine/bench/`. Both run on your computer and need the model (about 3 GB, downloaded on first use). Close Skyfall first, or the timings will be off.

```sh
cd engine
uv run playwright install chromium        # once

# 12 everyday tasks and 6 dense-toolbar tasks on test pages, in a hidden browser
uv run python bench/tasks_eval.py --model mlx-community/Qwen3.5-4B-4bit --set all --out results/mine.json     # Mac
uv run python bench/tasks_eval.py --model unsloth/Qwen3.5-4B-GGUF:Q4_K_M --set all --out results/mine.json     # Windows, Linux

# click accuracy on 60 real screenshots
uv run python bench/grounding_eval.py --model mlx-community/Qwen3.5-4B-4bit --widths 1280 --n 60
```

When you post numbers, include the computer (chip, memory), the system, and the model. One run is one sample: differences of a task or two are within noise.

**Trying another model** is a good contribution. Any MLX vision model id or GGUF repository can be passed as `--model` or `SKYFALL_MODEL`. If it needs a different prompt or reply format, that goes in a new file in `engine/skyfall_engine/adapters/`.

## The run log

Each task writes its steps to `engine/runs/steps.jsonl`: the action, the model's stated reasoning, timings and the answer. It never holds screenshots, but it does hold the text of your tasks and of what was typed, so read it before you share it and cut out anything private.

## Licence

Skyfall is Apache-2.0. By contributing you agree that your contribution is under the same licence. Do not paste in code you do not have the right to contribute.

Please also read the [code of conduct](CODE_OF_CONDUCT.md). To report a security problem, see [SECURITY.md](SECURITY.md) rather than opening a public issue.
