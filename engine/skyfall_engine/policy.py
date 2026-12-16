"""Policies: things that look at a frame and choose the next action.

`HoloPolicy` runs a Holo3.1 model through MLX, on a Mac. `LlamaPolicy`
(llama_backend.py) runs the same model through llama.cpp, on Windows and Linux.
`MockPolicy` replays a script, so the loop, server and host can be exercised
without model weights.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import Callable, Protocol

from PIL import Image

from skyfall_engine import elements as elements_mod
from skyfall_engine import platforms
from skyfall_engine.actions import Action, ActionError
from skyfall_engine.adapters import holo


@dataclass
class StepOutput:
    actions: list[Action]  # one reply can carry several; run them in order
    raw: str
    prompt_tokens: int = 0
    cached_tokens: int = 0
    gen_tokens: int = 0
    first_token_s: float = 0.0
    decode_s: float = 0.0
    notes: list[str] = field(default_factory=list)  # facts the model saved this step
    calls: list[str] = field(default_factory=list)  # the tools the model used, by name

    @property
    def action(self) -> Action:
        return self.actions[0]


class Policy(Protocol):
    name: str

    def load(self) -> None: ...
    def reset(self, task: str) -> None: ...
    def step(self, frame: Image.Image, on_first_token: Callable[[], None] | None = None) -> StepOutput: ...
    def record_result(self, result: str) -> None: ...
    def add_guidance(self, text: str) -> None: ...


class MockPolicy:
    """Replays a fixed list of actions, ending with an answer."""

    name = "mock"

    def __init__(self, script: list[Action] | None = None, delay_s: float = 0.05):
        self._script = script or [
            Action("key", keys=platforms.CURRENT.launcher_keys),
            Action("write", text=platforms.CURRENT.sample_app, press_enter=True),
            Action("answer", text=f"Opened {platforms.CURRENT.sample_app} (scripted mock run)."),
        ]
        self._delay = delay_s
        self._i = 0

    def load(self) -> None:
        pass

    def reset(self, task: str) -> None:
        self._i = 0

    def step(self, frame, on_first_token=None, on_action=None) -> StepOutput:
        time.sleep(self._delay)
        if on_first_token:
            on_first_token()
        action = self._script[min(self._i, len(self._script) - 1)]
        self._i += 1
        return StepOutput([action], raw=f"<mock {action.kind}>")

    def record_result(self, result: str) -> None:
        pass

    def add_guidance(self, text: str) -> None:
        pass


class _ForceToolCall:
    """Logits processor that guarantees a reply reaches a tool call.

    Until a tool call has started, end-of-turn tokens are blocked. Once `limit` tokens of
    reasoning have been generated, the tool-call token is forced at the end of the current
    sentence, or at twice the limit regardless. Cutting mid-sentence is avoided on purpose:
    the model then tends to finish the sentence inside a `write` call, typing its own
    thoughts into the user's app.
    """

    def __init__(self, tool_call_id: int, limit: int, stop_ids: tuple[int, ...] = (), decode=None):
        self.id, self.limit, self.stop_ids, self.decode = tool_call_id, limit, stop_ids, decode
        self.n, self.done = 0, False

    def _sentence_ended(self, token: int) -> bool:
        if self.decode is None:
            return True
        return self.decode([token]).rstrip(" ").endswith((".", "!", "?", "\n", ":"))

    def __call__(self, tokens, logits):
        import mlx.core as mx

        if self.done:
            return logits
        self.n += 1
        last = int(tokens[-1])
        # tokens ends with the prompt on the first call, so only later calls can show our tool call.
        if self.n > 1 and last == self.id:
            self.done = True
            return logits
        if self.n > self.limit * 2 or (self.n > self.limit and self._sentence_ended(last)):
            self.done = True
            forced = mx.full(logits.shape, -1e9, dtype=logits.dtype)
            forced[..., self.id] = 0
            return forced
        for stop in self.stop_ids:
            logits[..., stop] = -1e9
        return logits


MAX_NOTES, MAX_NOTE_CHARS = 12, 400
CALL_CLOSE = "</tool_call>"
OBS_OPEN, OBS_CLOSE = "<observation>\n", "\n</observation>"
EVICTED = "[screenshot evicted]"


class HoloPolicy:
    """Holo3.1 agent loop in the function-calling format, on MLX.

    Follows H Company's conventions: each step's screenshot goes in a user
    message wrapped in <observation> tags, the assistant turn stores only the
    parsed tool call, and tool results go back as tool messages. Older
    screenshots are replaced by a text placeholder.

    Speed comes from two things here:

    - Head cache. The system prompt and tool definitions (about 1,700 tokens)
      are identical on every step, so they are run through the model once at
      load and their KV cache is reused. mlx-vlm's own prefix cache refuses a
      suffix that contains an image, so this builds the cache directly and
      passes pre-tokenised inputs. If anything about the prompt stops matching
      the cached head, the step falls back to reading the whole prompt.
    - Reasoning cap. After `reason_tokens` tokens without a tool call, the
      tool-call token is forced, so a step can never be spent on prose alone.
    """

    def __init__(
        self,
        model_id: str = "mlx-community/Holo-3.1-4B-4bit",
        thinking: bool = False,
        keep_images: int = 1,
        max_tokens: int = 320,
        temperature: float = 0.0,
        direct: bool = False,
        keep_steps: int = 8,
        cache_head: bool = True,
        reason_tokens: int = 24,
        use_elements: bool = False,
    ):
        self.name = model_id
        self.model_id = model_id
        self.thinking = thinking
        self.keep_images = keep_images
        self.max_tokens = max_tokens if not thinking else max(max_tokens, 512)
        # A final answer is prose for the user, so it gets more room than an action does.
        self.answer_tokens = 900
        self.temperature = temperature
        # direct: start the reply inside the tool call, so the model cannot narrate first.
        # Faster per step, but in testing the 4B model then skipped steps (typing an app's
        # name without opening Spotlight) and declared tasks done early, so it is off by default.
        self.direct = direct and not thinking
        self.keep_steps = keep_steps
        self.cache_head = cache_head
        self.reason_tokens = 0 if thinking else reason_tokens
        # Offer the model the host's numbered list of controls (see elements.py). Off unless
        # asked for: the list adds several hundred tokens to every step.
        self.use_elements = use_elements
        self._elements: list[elements_mod.Element] = []
        self._model = self._processor = None
        self._messages: list[dict] = []
        self._images: list[Image.Image] = []
        self._head_ids: list[int] | None = None
        self._head_cache = None
        self._tool_call_id: int | None = None
        self._stop_ids: tuple[int, ...] = ()
        self._notes: list[str] = []
        self._decode = None

    def load(self) -> None:
        from mlx_vlm import load

        self._model, self._processor = load(self.model_id)
        tok = getattr(self._processor, "tokenizer", self._processor)
        ids = tok.encode("<tool_call>", add_special_tokens=False)
        self._tool_call_id = ids[0] if len(ids) == 1 else None
        stops = {getattr(tok, "eos_token_id", None)}
        for name in ("<|im_end|>", "<|endoftext|>"):
            one = tok.encode(name, add_special_tokens=False)
            if len(one) == 1:
                stops.add(one[0])
        self._stop_ids = tuple(i for i in stops if isinstance(i, int))
        self._decode = tok.decode
        if self.cache_head:
            try:
                self._build_head_cache()
            except Exception as e:  # caching is an optimisation; never let it stop the engine
                print(f"head cache disabled: {type(e).__name__}: {e}", flush=True)
                self._head_ids = self._head_cache = None

    @property
    def tools(self) -> list[dict]:
        return holo.TOOLS + holo.ELEMENT_TOOLS if self.use_elements else holo.TOOLS

    @property
    def system_prompt(self) -> str:
        return holo.SYSTEM_PROMPT + (holo.ELEMENT_PROMPT if self.use_elements else "")

    def set_elements(self, found: list) -> None:
        """The controls on the screen about to be shown, numbered for this step only."""
        self._elements = list(found) if self.use_elements else []

    def _resolve(self, batch):
        """Turn "control 12" into a click on that control's centre."""
        resolved = []
        for name, args, action in batch:
            if "number" in action.extra:
                target = elements_mod.pick(self._elements, action.extra["number"])
                if target is None:
                    raise ActionError(f"there is no control #{action.extra['number']} on this screen; the list has {len(self._elements)}")
                x, y = target.centre
                action = replace(action, x=x, y=y, element=target.name, extra={})
            resolved.append((name, args, action))
        return resolved

    def _prepare(self, text: str, images: list | None):
        from mlx_vlm.utils import prepare_inputs

        return prepare_inputs(
            self._processor,
            images=images or None,
            prompts=text,
            image_token_index=getattr(self._model.config, "image_token_index", None),
        )

    def _build_head_cache(self) -> None:
        """Run the fixed start of every prompt through the model once and keep its cache."""
        import mlx.core as mx
        from mlx_vlm.models import cache as cache_mod

        probe = [{"role": "system", "content": self.system_prompt}, {"role": "user", "content": "x"}]
        text = self._processor.apply_chat_template(
            probe, tools=self.tools, add_generation_prompt=False, tokenize=False, enable_thinking=self.thinking
        )
        # Everything up to where the task message begins is the same for every task.
        head_text = text.rsplit("<|im_start|>user\n", 1)[0]
        head_ids = self._prepare(head_text, None)["input_ids"]
        lm = self._model.language_model
        cache = cache_mod.make_prompt_cache(lm)
        out = lm(head_ids, inputs_embeds=lm.model.embed_tokens(head_ids), cache=cache)
        mx.eval(out.logits, [c.state for c in cache if hasattr(c, "state")])
        self._head_ids = head_ids[0].tolist()
        self._head_cache = cache

    def reset(self, task: str) -> None:
        self._messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": task},
        ]
        self._images = []
        self._notes = []

    # -- message bookkeeping -------------------------------------------------

    def _append_observation(self, frame: Image.Image) -> None:
        # Notes ride on the newest observation only, so they are never trimmed with old steps.
        for msg in self._messages:
            if msg["role"] == "user" and isinstance(msg["content"], list):
                msg["content"][0]["text"] = OBS_OPEN
        self._messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": self._notes_text() + elements_mod.listing(self._elements) + OBS_OPEN},
                    {"type": "image"},
                    {"type": "text", "text": OBS_CLOSE},
                ],
            }
        )
        self._images.append(frame)
        self._evict()
        self._trim_history()

    @property
    def saved_notes(self) -> list[str]:
        return list(self._notes)

    def _notes_text(self) -> str:
        if not self._notes:
            return ""
        return "Your notes from earlier screens:\n" + "\n".join(f"- {n}" for n in self._notes) + "\n"

    def _take_notes(self, batch) -> list[str]:
        """Copy any note into the running list; return the new ones.

        The note stays in the stored call too. With it removed, the model copied its own
        note-less scroll calls from the history and stopped taking notes after the first.
        """
        new = []
        for _, args, _ in batch:
            note = " ".join(args.get("note", "").split())[:MAX_NOTE_CHARS]
            if note and note.lower().strip(" .'\"") != "nothing" and note not in self._notes:
                self._notes.append(note)
                new.append(note)
        del self._notes[:-MAX_NOTES]
        return new

    def _trim_history(self) -> None:
        """Drop the oldest steps so the prompt, and the time to read it, stops growing."""
        def steps() -> int:
            return sum(1 for m in self._messages if m["role"] == "assistant")

        i = 2  # after the system prompt and the task
        while steps() > self.keep_steps and i < len(self._messages) - 1:
            # Keep anything the user said mid-task; drop old observations, calls and results.
            if self._messages[i]["role"] == "user" and isinstance(self._messages[i]["content"], str):
                i += 1
            else:
                del self._messages[i]

    def _evict(self) -> None:
        """Keep the newest `keep_images` screenshots; older ones become a text placeholder."""
        seen = 0
        for msg in reversed(self._messages):
            if msg["role"] != "user" or not isinstance(msg["content"], list):
                continue
            for chunk in msg["content"]:
                if chunk.get("type") != "image":
                    continue
                seen += 1
                if seen > self.keep_images:
                    chunk["type"], chunk["text"] = "text", EVICTED
        self._images = self._images[-self.keep_images :]

    def render_prompt(self) -> str:
        return self._processor.apply_chat_template(
            self._messages,
            tools=self.tools,
            add_generation_prompt=True,
            tokenize=False,
            enable_thinking=self.thinking,
        )

    # -- stepping ------------------------------------------------------------

    def step(self, frame: Image.Image, on_first_token=None, on_action=None) -> StepOutput:
        self._append_observation(frame)
        prompt = self.render_prompt()
        head = holo.CALL_OPEN if self.direct else ""
        prompt += head

        t0 = time.perf_counter()
        t_first = None
        text, last = head, None
        cached = 0
        n_chunks = 0
        closed = handed_over = 0
        for chunk in self._generate(prompt):
            if t_first is None:
                t_first = time.perf_counter() - t0
                if on_first_token:
                    on_first_token()
            text += chunk.text
            last = chunk
            cached = self._last_cached
            n_chunks += 1
            if n_chunks >= self.max_tokens and "<function=answer>" not in text:
                break
            # Streaming: the moment a call is complete, hand its action over so it can run
            # while the model is still writing the next one.
            if on_action is not None and text.count(CALL_CLOSE) > closed:
                closed = text.count(CALL_CLOSE)
                try:
                    so_far = self._resolve(holo.parse_batch(text[: text.rindex(CALL_CLOSE) + len(CALL_CLOSE)]))
                except ActionError:
                    break  # the final parse below reports it
                for _, _, action in so_far[handed_over:]:
                    if action.kind != "answer":
                        on_action(action)
                if len(so_far) < closed:
                    break  # this call was cut from the batch, so anything after it would be too
                handed_over = len(so_far)
            # Stop once the reply cannot usefully grow: the batch is full, or it has ended on an answer.
            if text.count("</tool_call>") >= holo.MAX_BATCH or (text.rstrip().endswith("</tool_call>") and "<function=answer>" in text):
                break
        total = time.perf_counter() - t0

        try:
            batch = self._resolve(holo.parse_batch(text))
        except ActionError:
            # Keep history well-formed so the next step can recover.
            self._messages.append({"role": "assistant", "content": holo.strip_thinking(text)[:300]})
            raise
        notes = self._take_notes(batch)
        # Store only the parsed call, never the reasoning.
        self._messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"type": "function", "function": {"name": n, "arguments": a}} for n, a, _ in batch],
            }
        )
        return StepOutput(
            actions=[action for _, _, action in batch],
            raw=text,
            notes=notes,
            calls=[name for name, _, _ in batch],
            prompt_tokens=(last.prompt_tokens if last else 0) + cached,
            cached_tokens=cached,
            gen_tokens=last.generation_tokens if last else 0,
            first_token_s=t_first or total,
            decode_s=total - (t_first or total),
        )

    def _generate(self, prompt: str):
        """Stream the reply, reading only the part of the prompt after the cached head when possible."""
        import copy

        from mlx_vlm import stream_generate

        kwargs: dict = dict(max_tokens=max(self.max_tokens, self.answer_tokens), temperature=self.temperature, enable_thinking=self.thinking)
        if self.reason_tokens and self._tool_call_id is not None and not self.direct:
            kwargs["logits_processors"] = [_ForceToolCall(self._tool_call_id, self.reason_tokens, self._stop_ids, self._decode)]

        self._last_cached = 0
        started = False
        if self._head_cache is not None:
            try:
                inputs = self._prepare(prompt, list(self._images))
                ids = inputs["input_ids"]
                h = len(self._head_ids)
                if ids.shape[1] > h and ids[0, :h].tolist() == self._head_ids:
                    extra = {k: v for k, v in inputs.items() if k not in ("input_ids", "pixel_values", "attention_mask")}
                    lm = self._model.language_model
                    # Positions must come from the whole prompt; the model slices them at the cache offset.
                    position_ids, rope_deltas = lm.get_rope_index(ids, extra.get("image_grid_thw"), None, None)
                    self._last_cached = h
                    started = False
                    for chunk in stream_generate(
                        self._model,
                        self._processor,
                        "",
                        input_ids=ids[:, h:],
                        pixel_values=inputs["pixel_values"],
                        mask=None,
                        position_ids=position_ids,
                        rope_deltas=rope_deltas,
                        prompt_cache=copy.deepcopy(self._head_cache),
                        **extra,
                        **kwargs,
                    ):
                        started = True
                        yield chunk
                    return
            except Exception as e:
                if started:  # part of a reply is already out; a second attempt would duplicate it
                    raise
                print(f"head cache skipped this step: {type(e).__name__}: {e}", flush=True)
                self._last_cached = 0
        if "logits_processors" in kwargs:
            kwargs["logits_processors"] = [_ForceToolCall(self._tool_call_id, self.reason_tokens, self._stop_ids, self._decode)]
        yield from stream_generate(self._model, self._processor, prompt, image=list(self._images), **kwargs)

    def record_result(self, result: str) -> None:
        self._messages.append({"role": "tool", "content": result})

    def add_guidance(self, text: str) -> None:
        """Fold something the user said mid-task into the conversation."""
        self._messages.append({"role": "user", "content": text})


def default_model() -> str:
    """On a Mac, Qwen 3.5 4B: in bench/tasks_eval.py it finished as many tasks as Holo 3.1 4B in
    fewer steps, with no malformed tool calls. MLX needs Apple Silicon, so everything else gets
    the same model as a GGUF file."""
    if platforms.CURRENT.name == "macos":
        return "mlx-community/Qwen3.5-4B-4bit"
    return "unsloth/Qwen3.5-4B-GGUF:Q4_K_M"


def make_policy(model: str, **kwargs) -> Policy:
    if model == "mock":
        return MockPolicy()
    if "gguf" in model.lower():
        from skyfall_engine.llama_backend import LlamaPolicy

        return LlamaPolicy(model, **kwargs)
    return HoloPolicy(model, **kwargs)
