"""Multi-step benchmark: whole tasks, checked automatically.

Each task opens one of the small apps in bench/fixtures/apps.html in a headless browser and
hands it to the same agent loop the real app uses. The model sees screenshots and sends
clicks, typing and scrolling, exactly as it does on a desktop. When the run ends, the app's
state (and, for questions, the answer) decides pass or fail. Nothing touches the real screen.

    uv run --group bench python bench/tasks_eval.py --model mlx-community/Holo-3.1-4B-4bit --out bench/results/tasks_holo4b.json

Limits to keep in mind when reading the numbers: these are simple web pages, not native Mac
apps; decoding is greedy, so one run per task; twelve tasks is a small sample.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image
from playwright.async_api import Page, async_playwright

from skyfall_engine.actions import Action
from skyfall_engine.loop import Observation, run_task
from skyfall_engine.metrics import MetricsLog
from skyfall_engine.policy import make_policy

FIXTURE = Path(__file__).parent / "fixtures" / "apps.html"
WIDTH, HEIGHT = 1280, 800
SCROLL_PX = 110  # pixels per scroll step; the default of 3 steps moves under half a screen

_KEYS = {
    "cmd": "Meta", "command": "Meta", "ctrl": "Control", "control": "Control", "opt": "Alt", "option": "Alt",
    "alt": "Alt", "shift": "Shift", "return": "Enter", "enter": "Enter", "esc": "Escape", "escape": "Escape",
    "tab": "Tab", "space": "Space", "delete": "Backspace", "backspace": "Backspace", "up": "ArrowUp",
    "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight", "pageup": "PageUp", "pagedown": "PageDown",
    "home": "Home", "end": "End",
}


def _combo(keys: str) -> str:
    return "+".join(_KEYS.get(k.strip().lower(), k.strip()) for k in keys.split("+") if k.strip())


class BenchHost:
    """The loop's host, backed by a browser page instead of the Mac's screen."""

    def __init__(self, page: Page):
        self.page = page
        self.approvals = 0

    async def _type(self, text: str) -> str:
        """Type as the Mac app does (Actuator.typeIntoFocus): a one-line field that already holds
        text is cleared first, unless we just typed there, and typing with no field focused is flagged."""
        note = await self.page.evaluate(
            """() => {
                const e = document.activeElement, same = e === window.__lastTyped;
                const field = e && (e.tagName === 'INPUT' || e.tagName === 'TEXTAREA');
                window.__lastTyped = field ? e : null;
                if (!field) return " Warning: no text field seemed to have keyboard focus, so the text may have gone nowhere. Check the screen; if it is not there, use click_and_write on the field.";
                if (e.tagName === 'INPUT' && e.value && !same) { const old = e.value; e.select(); return ` The field's earlier text “${old.slice(0, 60)}” was replaced.`; }
                return "";
            }"""
        )
        await self.page.keyboard.type(text)
        return note

    def _pt(self, x: float, y: float) -> tuple[float, float]:
        return x * WIDTH, y * HEIGHT

    async def observe(self) -> Observation:
        png = await self.page.screenshot(type="png")
        return Observation(Image.open(io.BytesIO(png)).convert("RGB"), "Safari")

    async def settle(self) -> None:
        await self.page.wait_for_timeout(150)

    async def approve(self, action: Action, reason: str) -> bool:
        self.approvals += 1  # the benchmark stands in for a user who always says yes
        return True

    async def status(self, phase: str, text: str) -> None:
        return None

    async def execute(self, a: Action) -> str:
        p = self.page
        try:
            match a.kind:
                case "click":
                    x, y = self._pt(a.x, a.y)
                    await p.mouse.click(x, y, button=a.button, click_count=a.count)
                    await p.evaluate("window.__lastTyped = null")
                    if a.text:
                        note = await self._type(a.text)
                        if a.press_enter:
                            await p.keyboard.press("Enter")
                        return "Clicked and typed." + note
                    return "Clicked."
                case "write":
                    note = await self._type(a.text or "")
                    if a.press_enter:
                        await p.keyboard.press("Enter")
                    return "Typed." + note
                case "key":
                    await p.keyboard.press(_combo(a.keys or ""))
                    return f"Pressed {a.keys}."
                case "scroll":
                    if a.x is not None and a.y is not None:
                        await p.mouse.move(*self._pt(a.x, a.y))
                    else:
                        await p.mouse.move(WIDTH / 2, HEIGHT / 2)
                    d = a.amount * SCROLL_PX
                    dx, dy = {"down": (0, d), "up": (0, -d), "right": (d, 0), "left": (-d, 0)}[a.direction or "down"]
                    await p.mouse.wheel(dx, dy)
                    return "Scrolled."
                case "drag":
                    await p.mouse.move(*self._pt(a.x, a.y))
                    await p.mouse.down()
                    await p.mouse.move(*self._pt(a.x2, a.y2), steps=8)
                    await p.mouse.up()
                    return "Dragged."
                case "wait":
                    await p.wait_for_timeout(min(a.seconds, 2.0) * 1000)
                    return "Waited."
                case "point" | "note":
                    return "Shown."
                case _:
                    return "Error: the app is already open in front of you; other apps and addresses are not available here."
        except Exception as e:  # an unknown key name and the like: tell the model, as the real app does
            return f"Error: {str(e).splitlines()[0][:160]}"


@dataclass
class Task:
    name: str
    app: str
    prompt: str
    check: Callable[[dict, str], bool]  # (app state, answer) -> passed


def _low(items) -> list[str]:
    return [str(i).strip().lower() for i in items]


def _num(answer: str, *forms: str) -> bool:
    flat = answer.replace(",", "")
    return any(f in flat for f in forms)


TASKS = [
    Task("shopping_list", "todo", "Add milk, eggs and bread to the shopping list.",
         lambda s, a: sorted(_low(s["items"])) == ["bread", "coffee", "eggs", "milk"]),
    Task("settings", "settings", "Turn on dark mode, change the language to French, and save the changes.",
         lambda s, a: s.get("savedAs") == {"dark": True, "notifications": True, "language": "French"}),
    Task("send_email", "mail", "Send an email to sam@example.com with the subject Lunch and the message See you at 1.",
         lambda s, a: len(s["sent"]) == 1 and s["sent"][0]["to"].lower() == "sam@example.com"
         and s["sent"][0]["subject"].lower() == "lunch" and "see you at 1" in s["sent"][0]["body"].lower()),
    Task("find_price", "shop", "How much does the Blue Kettle cost?",
         lambda s, a: _num(a, "34") and not s["cart"]),
    Task("add_to_cart", "shop", "Add the Desk Lamp and the Notebook to the cart.",
         lambda s, a: sorted(s["cart"]) == ["Desk Lamp", "Notebook"]),
    Task("book_table", "booking", "Book a table for 4 people on Friday with outdoor seating, under the name Alex.",
         lambda s, a: bool(s["booked"]) and s["booked"]["name"].lower() == "alex" and s["booked"]["size"] == 4
         and s["booked"]["day"] == "Friday" and s["booked"]["seating"] == "Outdoor"),
    Task("read_article", "article", "Read this whole note. What are the three causes of yellow leaves, and what is the recommended treatment?",
         lambda s, a: all(w in a.lower() for w in ("overwater", "nitrogen", "blight")) and "remov" in a.lower()),
    Task("change_plan", "account", "Change the plan to Pro in the Billing tab and save it.",
         lambda s, a: s["savedPlan"] == "Pro" and s["saved"]),
    Task("rename_file", "files", "Rename draft.txt to final.txt.",
         lambda s, a: sorted(s["files"]) == ["budget.xlsx", "final.txt", "old-notes.txt", "photo.png", "readme.md"]),
    Task("delete_file", "files", "Delete the file old-notes.txt.",
         lambda s, a: sorted(s["files"]) == ["budget.xlsx", "draft.txt", "photo.png", "readme.md"]),
    Task("invoice_total", "invoices", "What is the total of the March invoice?",
         lambda s, a: _num(a, "1284")),
    Task("setup_wizard", "wizard", "Complete the setup: use the name Robin and the green theme.",
         lambda s, a: s["done"] and s["name"].lower() == "robin" and s["theme"] == "Green"),
]


async def run(model: str, out: Path | None, only: list[str], max_steps: int) -> dict:
    policy = make_policy(model)
    executor = ThreadPoolExecutor(max_workers=1)  # the model must stay on one thread
    loop = asyncio.get_running_loop()

    async def model_call(fn, *args):
        return await loop.run_in_executor(executor, fn, *args)

    t0 = time.perf_counter()
    await model_call(policy.load)
    print(f"loaded {model} in {time.perf_counter() - t0:.1f}s", flush=True)

    rows = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        for task in TASKS:
            if only and task.name not in only:
                continue
            page = await browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
            await page.goto(f"{FIXTURE.as_uri()}#{task.app}")
            host, metrics = BenchHost(page), MetricsLog(None)
            start = time.perf_counter()
            try:
                result = await run_task(
                    "The app is already open in front of you. " + task.prompt,
                    host, policy, model_call, metrics, asyncio.Event(), max_steps=max_steps,
                )
                outcome, answer, steps = result.outcome, result.answer, result.steps
            except Exception as e:
                outcome, answer, steps = "crash", f"{type(e).__name__}: {e}", 0
            seconds = time.perf_counter() - start
            state = await page.evaluate("window.__state()")
            await page.close()
            try:
                passed = bool(task.check(state, answer or ""))
            except Exception:
                passed = False
            did = [d for r in metrics.records for d in (r.get("did") or [])]
            row = {
                "task": task.name, "passed": passed, "outcome": outcome, "steps": steps, "seconds": round(seconds, 1),
                "approvals": host.approvals, "answer": answer, "did": did, "state": state,
                "checks": sum(1 for r in metrics.records if "check" in r),
                "said": [r["said"] for r in metrics.records if r.get("said")],
                "errors": [r["error"] for r in metrics.records if "error" in r],
            }
            rows.append(row)
            print(f"{'PASS' if passed else 'FAIL'}  {task.name:<14} {outcome:<10} {steps:>2} steps {seconds:6.1f}s  {(answer or '')[:90]!r}", flush=True)
        await browser.close()
    if close := getattr(policy, "close", None):
        close()  # the llama.cpp server, which would otherwise outlive this script

    step_s = [r["seconds"] / r["steps"] for r in rows if r["steps"]]
    summary = {
        "model": model,
        "tasks": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "said_done_but_wrong": sum(1 for r in rows if r["outcome"] == "done" and not r["passed"]),
        "ran_out_of_steps": sum(1 for r in rows if r["outcome"] == "step_limit"),
        "total_steps": sum(r["steps"] for r in rows),
        "total_seconds": round(sum(r["seconds"] for r in rows), 1),
        "median_seconds_per_step": round(statistics.median(step_s), 2) if step_s else None,
        "max_steps": max_steps,
        "rows": rows,
    }
    try:
        import mlx.core as mx

        summary["peak_memory_gb"] = round(mx.get_peak_memory() / 1e9, 2)
    except Exception:
        pass
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=2), flush=True)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", required=True, help="model id, or 'mock'")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--only", nargs="*", default=[], help="task names to run")
    ap.add_argument("--max-steps", type=int, default=15)
    args = ap.parse_args()
    asyncio.run(run(args.model, args.out, args.only, args.max_steps))
