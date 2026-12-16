<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/skyfall-mark-white.svg">
  <img src="assets/skyfall-mark.svg" width="96" height="96" alt="">
</picture>

# Skyfall

**The open source AI that uses your computer and keeps your screen on it.**

Say or type a task. Skyfall looks at your screen, then clicks and types until it is done. The model runs on your own Mac, Windows or Linux computer, so there is no account, no API key and no bill, and no picture of your screen is sent anywhere.

[![Tests](https://github.com/ToxicShot09/skyfall/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/ToxicShot09/skyfall/actions/workflows/test.yml) [![Licence: Apache 2.0](https://img.shields.io/badge/licence-Apache_2.0-005cd1)](LICENSE) [![Contributions welcome](https://img.shields.io/badge/contributions-welcome-0d6e30)](CONTRIBUTING.md)

**[Try the demo](https://skyfall-silk.vercel.app)** · [Install](#install) · [How it works](docs/how-it-works.md) · [Contribute](CONTRIBUTING.md) · [Ask a question](https://github.com/ToxicShot09/skyfall/discussions)

![Skyfall answers an email: it listens, types a reply, asks before pressing Send, and finishes](assets/demo.gif)

*The demo from the website. On a base M5 Mac, a real step takes about 4 seconds.*

> **It is early.** Short tasks that fit on a page or two usually finish. Long tasks across many pages often do not, because a model small enough for a laptop plans poorly over many steps. The Mac version works from start to finish. Windows and Linux are new and [need testers](https://github.com/ToxicShot09/skyfall/issues/new?template=2-ran-on-my-computer.yml).

## Why it exists

An AI that operates your computer sees everything on it: messages, bank pages, work you may not be allowed to share. Most of them send that to a company's servers. Skyfall is for the times when you can't, or won't.

| | Skyfall | OpenAI's Skydive |
|---|---|---|
| Your screen | stays on your computer | sent to OpenAI as live video |
| Works on | Mac, Windows, Linux | Mac |
| Price | free | with ChatGPT Pro or Business Premium, from $100 a month |
| Code | open, Apache 2.0 | closed |
| Speed and long tasks | slow, about 4 seconds a step, and long tasks often fail | far faster and more capable |

Skydive details are from press reports in December 2026 ([VentureBeat](https://venturebeat.com/orchestration/openai-unveils-skydive-a-persistent-audio-visual-agent-that-controls-your-entire-computer-by-voice-in-near-realtime), [DataCamp](https://www.datacamp.com/blog/openai-skydive)). Skyfall began as an open take on the same idea. It is an independent project and is not affiliated with OpenAI.

Skyfall is an app to use, not a toolkit. To build your own agent, look at [Cua](https://github.com/trycua/cua) or [Agent S](https://github.com/simular-ai/Agent-S).

## Install

You need 16 GB of memory, and an Apple silicon Mac with macOS 14, Windows 10, or a recent Linux. One command sets everything up and downloads the models, about 5 GB. It never asks for administrator rights, and running it again updates Skyfall.

On a Mac or Linux, in a terminal:

```sh
curl -fsSL https://raw.githubusercontent.com/ToxicShot09/skyfall/main/install.sh | bash
```

On Windows, in PowerShell (it needs [Git](https://git-scm.com)):

```powershell
irm https://raw.githubusercontent.com/ToxicShot09/skyfall/main/install.ps1 | iex
```

[What each system needs, settings and fixes](docs/install.md)

| | Mac | Windows and Linux |
|---|---|---|
| Open it from any app | Shift Option Space | Ctrl Alt Space |
| Talk | hold right Option | hold right Ctrl |
| **Stop** | **Esc twice** | **Esc twice** |

On Wayland the keys [work differently](docs/install.md#linux).

## What it does

- **Takes typed or spoken tasks,** with a live transcript. Speech is turned into text on your computer.
- **Works your way.** It can act for you, ask before each step, or point while you click.
- **Asks before risky steps,** such as anything that says send, delete or buy, and stays out of password managers.
- **Runs short commands at once.** "Scroll down", "next tab" and "open Safari" need no model.
- **Explains your screen.** Ask it to label what you see, and it writes notes beside each thing.

[All of it, with the limits](docs/how-it-works.md#what-it-can-do)

## Help build it

**The open question: how good can a model that fits on a laptop get at using a computer?** Everything here can be measured, so you can see whether a change helped.

| Test | Best so far |
|---|---|
| 12 everyday tasks | 12 of 12 |
| 6 tasks on a toolbar of small icons | **2 of 6** |
| Long tasks across many pages | **no test yet** |

[How these are measured](docs/how-it-works.md#measurements)

You don't need a fast computer or the models to start: most of the code, and every automatic test, runs without them.

- **Five minutes:** [tell us how it runs on your computer](https://github.com/ToxicShot09/skyfall/issues/new?template=2-ran-on-my-computer.yml). Windows and Linux reports help the most.
- **An evening:** pick a [good first issue](https://github.com/ToxicShot09/skyfall/labels/good%20first%20issue).
- **A real challenge:** beat a score above, or take on a [help wanted](https://github.com/ToxicShot09/skyfall/labels/help%20wanted) issue.

[CONTRIBUTING.md](CONTRIBUTING.md) gets you from a clone to passing tests in a few minutes.

## Safety

Skyfall controls your real mouse and keyboard. Treat it as experimental.

- Actions that look irreversible or outward-facing (targets that mention send, delete, buy and similar; shortcuts such as Cmd+Q or Alt+F4; typed shell commands such as `sudo`, `rm -` or `Remove-Item`) wait for you to approve them in the Skyfall window.
- Skyfall refuses to act inside password managers. On Wayland this relies on the password manager reporting itself to the accessibility service, and not all of them do.
- The gate is a keyword check on what the model says it is doing. It will miss things. Do not leave Skyfall running unattended, and avoid using it with sensitive accounts open.
- A model that reads the screen can be misled by text on the screen.

Found a way around a safety check? [Report it privately](SECURITY.md).

## Models and licences

| Role | Model | Licence |
|---|---|---|
| Computer use, the default | [Qwen3.5 4B](https://huggingface.co/Qwen/Qwen3.5-4B) by Alibaba, [MLX 4-bit build](https://huggingface.co/mlx-community/Qwen3.5-4B-4bit) on a Mac, [GGUF 4-bit build](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF) elsewhere | Apache-2.0 |
| Computer use, better at small icons: in the menu on a Mac, with `SKYFALL_MODEL` elsewhere | [Holo3.1 4B](https://huggingface.co/Hcompany/Holo-3.1-4B) by H Company, [MLX 4-bit build](https://huggingface.co/mlx-community/Holo-3.1-4B-4bit) on a Mac, [GGUF 4-bit build](https://huggingface.co/mradermacher/Holo-3.1-4B-GGUF) elsewhere | Apache-2.0 |
| Speech to text | Parakeet TDT 0.6B v3 by NVIDIA, [MLX build](https://huggingface.co/mlx-community/parakeet-tdt-0.6b-v3) on a Mac, [ONNX build](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx) elsewhere | CC-BY-4.0 |

Skyfall's own code is Apache-2.0. llama.cpp, which the setup scripts download for Windows and Linux, is MIT.
