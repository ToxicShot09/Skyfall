"""`python -m skyfall_desktop --check`: what works on this computer and what is missing.

Looks at the screen once and asks which app is in front. It does not click or type.
"""

from __future__ import annotations

import os
import platform
import sys
from collections.abc import Callable

from skyfall_desktop import voice
from skyfall_desktop.platform.base import SetupNeeded


def run() -> int:
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon
    from skyfall_engine import llama_backend, llama_runtime
    from skyfall_engine.policy import default_model

    from skyfall_desktop.platform import current, is_wayland

    ok = True

    def report(name: str, works: bool, detail: str = "", needed: bool = True) -> None:
        nonlocal ok
        ok = ok and (works or not needed)
        print(f"{'ok     ' if works else 'MISSING' if needed else 'off    '}  {name}{': ' + detail if detail else ''}")

    def attempt(name: str, f: Callable[[], str], needed: bool = True) -> None:
        try:
            report(name, True, f())
        except SetupNeeded as e:
            report(name, False, str(e), needed)
        except Exception as e:
            report(name, False, f"{type(e).__name__}: {e}", needed)

    session = ""
    if sys.platform.startswith("linux"):
        session = f", {'Wayland' if is_wayland() else 'X11'}, {os.environ.get('XDG_CURRENT_DESKTOP') or 'unknown desktop'}"
    print(f"{platform.system()} {platform.release()} {platform.machine()}{session}\n")

    app = QApplication(sys.argv[:1])  # also makes screen positions exact on scaled displays
    desktop = current()
    try:
        desktop.start()
    except SetupNeeded as e:
        report("Permission and tools", False, str(e))
    else:
        report("Permission and tools", True)
        attempt("Seeing the screen", lambda: "{} x {}".format(*desktop.grab().size))
        attempt("App in front", lambda: desktop.frontmost_app() or "none right now", needed=False)
        where = desktop.pointer()
        attempt("Names of controls", lambda: str(desktop.inspect(*(where or (0.5, 0.5))) or "nothing under the pointer, or not available here"), needed=False)
    finally:
        desktop.close()
    report("Tray icon", QSystemTrayIcon.isSystemTrayAvailable(), needed=False)
    problem = voice.available()
    report("Microphone", problem is None, problem or "", needed=False)

    attempt("llama.cpp", lambda: str(llama_runtime.find()))
    model = os.environ.get("SKYFALL_MODEL") or default_model()
    attempt(f"Model {model}", lambda: model_state(llama_backend, model), needed=False)
    del app
    print("\nReady to run." if ok else "\nFix what is missing, then run this again.")
    return 0 if ok else 1


def model_state(llama_backend, model: str) -> str:
    from huggingface_hub import scan_cache_dir

    repo = llama_backend.split_model_id(model)[0]
    size = next((r.size_on_disk for r in scan_cache_dir().repos if r.repo_id == repo), 0)
    return f"{size / 1e9:.1f} GB downloaded" if size else "not downloaded yet; the first launch does that"
