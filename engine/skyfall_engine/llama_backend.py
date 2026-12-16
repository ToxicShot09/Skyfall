"""The model on llama.cpp, for computers without MLX (Windows and Linux).

The engine starts `llama-server` on a private local port and sends it raw prompts. Everything
that makes the agent behave (the prompt format, notes, history, parsing) is inherited from
`HoloPolicy`; this file only replaces how the model is loaded and how tokens come back.

The two things that keep a step short on the Mac have direct counterparts here:

- Head cache. llama-server reuses the longest prompt prefix it has already read. This model
  can only be rewound to a saved checkpoint, so `load` sends the fixed head of the prompt on
  its own once, which leaves a checkpoint right at its end.
- Reasoning cap. A grammar plays the part of `_ForceToolCall`: a short stretch of prose that
  ends with its sentence, and then a tool call.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from skyfall_engine import llama_runtime
from skyfall_engine.adapters import holo
from skyfall_engine.policy import HoloPolicy

CONTEXT_TOKENS = 16_384  # head + 8 steps of history + notes + one 1280-wide screenshot is about 5,000
LOAD_TIMEOUT_S = 600  # a slow disk and several GB
REPLY_TIMEOUT_S = 600  # without a graphics card, reading a screenshot can take minutes
CHARS_PER_TOKEN = 4
# How the chat template writes an image. llama-server puts the two outer tokens in itself.
IMAGE_SLOT = "<|vision_start|><|image_pad|><|vision_end|>"


def split_model_id(model: str) -> tuple[str, str]:
    """'owner/repo:Q4_K_M' -> ('owner/repo', 'Q4_K_M'). The same form llama.cpp uses."""
    repo, _, quant = model.partition(":")
    return repo, quant or "Q4_K_M"


def pick_files(names: list[str], quant: str) -> tuple[str, str]:
    """(model file, vision file) out of a GGUF repo's file list."""
    ggufs = sorted(n for n in names if n.lower().endswith(".gguf"))
    vision = [n for n in ggufs if "mmproj" in n.lower()]
    models = [n for n in ggufs if n not in vision and quant.lower() in n.lower()]
    if not models or not vision:
        raise FileNotFoundError(f"no {quant} model with a vision (mmproj) file among: {', '.join(ggufs) or 'no GGUF files'}")
    # The vision part is small, so take it at full precision when there is a choice.
    vision.sort(key=lambda n: (not n.lower().endswith("-f16.gguf"), n))
    return models[0], vision[0]


def download(model: str) -> tuple[Path, Path]:
    """Fetch the two files, or find them in the Hugging Face cache. Works offline once fetched."""
    from huggingface_hub import list_repo_files, snapshot_download

    repo, quant = split_model_id(model)
    try:
        # Repos name their files differently (f16, F16, BF16...), so choose from the real list
        # and fetch exactly those two, not every file a loose pattern happens to match.
        wanted = list(pick_files(list_repo_files(repo), quant))
        folder = Path(snapshot_download(repo, allow_patterns=wanted))
    except (OSError, ValueError) as e:
        if isinstance(e, FileNotFoundError):
            raise
        folder = Path(snapshot_download(repo, local_files_only=True))  # offline: use what is already here
    weights, vision = pick_files([p.name for p in folder.glob("*.gguf")], quant)
    return folder / weights, folder / vision


def reply_grammar(reason_tokens: int) -> str:
    """Up to `reason_tokens` of free text, then on to the end of that sentence, then a tool call.

    Cutting mid-sentence is avoided for the same reason as in `_ForceToolCall`. At twice the
    limit the sentence is ended regardless.
    """
    n = reason_tokens * CHARS_PER_TOKEN
    return (
        'root ::= reason "<tool_call>\\n<function=" .*\n'
        f"reason ::= [^<]{{0,{n}}} ([^<.!?:\\n]{{0,{n}}} [.!?:\\n] [ \\n]{{0,2}})?\n"
    )


def compile_template(source: str):
    """The model's own chat template, rendered the way Hugging Face's tokenizer renders it."""
    from jinja2.ext import loopcontrols
    from jinja2.sandbox import ImmutableSandboxedEnvironment

    def raise_exception(message: str):
        raise ValueError(message)

    env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True, extensions=[loopcontrols])
    env.filters["tojson"] = lambda value, **kw: json.dumps(value, ensure_ascii=False, **kw)
    env.globals["raise_exception"] = raise_exception
    return env.from_string(source)


@dataclass
class _Chunk:
    """The fields `HoloPolicy.step` reads, named as mlx-vlm names them."""

    text: str
    prompt_tokens: int = 0  # read this step, not counting what was cached
    generation_tokens: int = 0


class LlamaServer:
    """One llama-server process, reachable only with a key made for this run."""

    def __init__(self, weights: Path, vision: Path):
        self.weights, self.vision = weights, vision
        self.key = secrets.token_hex(16)
        self.image_marker = f"<__media_{secrets.token_hex(12)}__>"
        self.port = 0
        self._process: subprocess.Popen | None = None

    def start(self) -> None:
        program = llama_runtime.find()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        args = [
            str(program), "-m", str(self.weights), "--mmproj", str(self.vision),
            "--host", "127.0.0.1", "--port", str(self.port), "--no-ui",
            "-np", "1", "-c", str(CONTEXT_TOKENS), "--cache-ram", "0",
        ]
        # The key and the image marker go by environment, so they never show in a process list.
        env = os.environ | {"LLAMA_API_KEY": self.key, "LLAMA_MEDIA_MARKER": self.image_marker}
        env.pop("SKYFALL_TOKEN", None)
        # On Windows a console program started from a windowless one would open a black window.
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self._process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, cwd=program.parent, creationflags=flags)
        deadline = time.monotonic() + LOAD_TIMEOUT_S
        while time.monotonic() < deadline:
            if (code := self._process.poll()) is not None:
                raise RuntimeError(f"llama-server stopped while loading the model (exit code {code}). The engine log has the details.")
            try:
                if self._request("GET", "/health", timeout=5)[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.2)
        self.stop()
        raise RuntimeError(f"llama-server did not load the model within {LOAD_TIMEOUT_S} s.")

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()

    def _connect(self, method: str, path: str, body: dict | None, timeout: float) -> http.client.HTTPConnection:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        headers = {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        return conn

    def _request(self, method: str, path: str, body: dict | None = None, timeout: float = REPLY_TIMEOUT_S) -> tuple[int, bytes]:
        conn = self._connect(method, path, body, timeout)
        try:
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def get(self, path: str) -> dict:
        status, body = self._request("GET", path, timeout=30)
        if status != 200:
            raise RuntimeError(f"llama-server {path}: {status} {body[:300].decode(errors='replace')}")
        return json.loads(body)

    def complete(self, body: dict):
        """Yield the server's events for one completion. Closing this generator stops the model."""
        conn = self._connect("POST", "/completion", body | {"stream": True}, REPLY_TIMEOUT_S)
        try:
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"llama-server: {response.status} {response.read()[:300].decode(errors='replace')}")
            while line := response.readline():
                line = line.strip()
                if line.startswith(b"error:"):
                    raise RuntimeError(f"llama-server: {line[6:].decode(errors='replace').strip()[:300]}")
                if not line.startswith(b"data:") or line == b"data: [DONE]":
                    continue  # blank separators and keep-alive comments
                event = json.loads(line[5:])
                if "error" in event:
                    raise RuntimeError(f"llama-server: {event['error'].get('message', event['error'])}")
                yield event
                if event.get("stop"):
                    return
        finally:
            conn.close()


class LlamaPolicy(HoloPolicy):
    def __init__(self, model_id: str, **kwargs):
        super().__init__(model_id, **kwargs)
        self._server: LlamaServer | None = None
        self._template = None

    def load(self) -> None:
        llama_runtime.find()  # say so now if it is missing, not after a 3 GB download
        self._server = LlamaServer(*download(self.model_id))
        self._server.start()
        self._template = compile_template(self._server.get("/props")["chat_template"])
        if self.cache_head:
            self._read_head()

    def close(self) -> None:
        if self._server is not None:
            self._server.stop()

    def _render(self, messages: list[dict], add_generation_prompt: bool) -> str:
        return self._template.render(
            messages=messages, tools=self.tools, add_generation_prompt=add_generation_prompt, enable_thinking=self.thinking
        )

    def render_prompt(self) -> str:
        return self._render(self._messages, add_generation_prompt=True)

    def _read_head(self) -> None:
        """Have the server read the fixed start of every prompt once. Later prompts continue from it."""
        probe = [{"role": "system", "content": self.system_prompt}, {"role": "user", "content": "x"}]
        head = self._render(probe, add_generation_prompt=False).rsplit("<|im_start|>user\n", 1)[0]
        for _ in self._server.complete({"prompt": {"prompt_string": head}, "n_predict": 1, "cache_prompt": True, "id_slot": 0}):
            pass

    def _generate(self, prompt: str):
        self._last_cached = 0
        body = {
            "prompt": self._with_images(prompt),
            "n_predict": max(self.max_tokens, self.answer_tokens),
            "temperature": self.temperature,
            "cache_prompt": True,
            "id_slot": 0,
            "timings_per_token": True,
            # Show the tags the parser looks for even where the model file marks them as special.
            "preserved_tokens": ["<tool_call>", "</tool_call>"],
        }
        if self.reason_tokens and not self.direct:
            body["grammar"] = reply_grammar(self.reason_tokens)
        for event in self._server.complete(body):
            timings = event.get("timings") or {}
            self._last_cached = timings.get("cache_n", self._last_cached)
            if not event.get("content") and not event.get("stop"):
                continue  # sent before the first token, so it must not count as one
            yield _Chunk(event.get("content", ""), timings.get("prompt_n", 0), timings.get("predicted_n", 0))

    def _with_images(self, prompt: str) -> dict:
        data = []
        for image in self._images:
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=95)
            data.append(base64.b64encode(buffer.getvalue()).decode())
        return {"prompt_string": prompt.replace(IMAGE_SLOT, self._server.image_marker), "multimodal_data": data}
