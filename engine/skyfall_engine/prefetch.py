"""Download the models now, so the first launch does not have to.

    python -m skyfall_engine.prefetch

Fetches this computer's default model (or SKYFALL_MODEL) and the speech model (or
SKYFALL_VOICE_MODEL; empty skips it) into the Hugging Face cache, where the engine looks
for them. Safe to run again: files already present are not downloaded twice.
"""

from __future__ import annotations

import os

from skyfall_engine import asr, platforms
from skyfall_engine.policy import default_model


def fetch_model(model: str) -> None:
    if model == "mock":
        return
    if "gguf" in model.lower():
        from skyfall_engine.llama_backend import download

        download(model)
    else:
        from huggingface_hub import snapshot_download

        snapshot_download(model)


def fetch_voice(model: str) -> None:
    if platforms.CURRENT.name == "macos" and not model.startswith("nemo-"):
        from huggingface_hub import snapshot_download

        snapshot_download(model)
    else:
        # onnx-asr fetches its own files when the model is first loaded.
        asr.OnnxTranscriber(model).load()


def main() -> None:
    model = os.environ.get("SKYFALL_MODEL") or default_model()
    print(f"Model: {model}", flush=True)
    fetch_model(model)
    voice = os.environ.get("SKYFALL_VOICE_MODEL", asr.DEFAULT_MODEL)
    if voice:
        print(f"Speech: {voice}", flush=True)
        fetch_voice(voice)
    print("Models are ready.")


if __name__ == "__main__":
    main()
