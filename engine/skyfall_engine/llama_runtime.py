"""The llama.cpp program that runs the model on Windows and Linux.

Skyfall uses one fixed, checksummed build from the llama.cpp project. The setup script
installs it with

    python -m skyfall_engine.llama_runtime

and nothing is downloaded behind the user's back later. The Vulkan build covers NVIDIA, AMD
and Intel graphics with one download and falls back to the processor when there is none. To
use another build (CUDA, ROCm, your own), set SKYFALL_LLAMA_SERVER to its llama-server.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

BUILD = "b13335"
_URL = "https://github.com/ggml-org/llama.cpp/releases/download/{build}/{name}"
# (system, processor) -> file name and SHA-256, as published with the release.
_ASSETS = {
    ("windows", "x64"): (f"llama-{BUILD}-bin-win-vulkan-x64.zip", "fa8d292503cb37e6962828649550eeef45418c5ebb31a8503a1fef11199174cf"),
    ("windows", "arm64"): (f"llama-{BUILD}-bin-win-vulkan-arm64.zip", "781bd1f6e7d79cbfc8d0f6359e8e781b9da235dce3172700c8630de85b802ff7"),
    ("linux", "x64"): (f"llama-{BUILD}-bin-ubuntu-vulkan-x64.tar.gz", "b369fd54eeb93605318d36654998dbc6938ed866f25d95d3ed4a5bf2363e25f3"),
    ("linux", "arm64"): (f"llama-{BUILD}-bin-ubuntu-vulkan-arm64.tar.gz", "d9a33abcb3d7f2118887a704192d8b441401d8cddd59f029973a4dd38cb7a398"),
    ("macos", "arm64"): (f"llama-{BUILD}-bin-macos-arm64.tar.gz", "b2b4a5f84587254a49bdfe3a42ccd4678a15c87484d864e44a6f43f44defe2e6"),
}


class RuntimeMissing(RuntimeError):
    pass


def data_dir() -> Path:
    """Where Skyfall keeps what it installs, on each system."""
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Skyfall"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Skyfall"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "skyfall"


def asset(system: str = sys.platform, machine: str | None = None) -> tuple[str, str]:
    """The file name and checksum of the build for this computer."""
    system = {"win32": "windows", "darwin": "macos"}.get(system, "linux")
    machine = (machine or platform.machine()).lower()
    processor = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(machine, machine)
    try:
        return _ASSETS[system, processor]
    except KeyError:
        raise RuntimeMissing(
            f"There is no ready-made llama.cpp build for {system} on {machine}. Build it yourself and set SKYFALL_LLAMA_SERVER."
        ) from None


def _find_in(folder: Path) -> Path | None:
    name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    return next((p for p in sorted(folder.rglob(name)) if p.is_file()), None) if folder.is_dir() else None


def install_dir() -> Path:
    return data_dir() / "llama.cpp" / BUILD


def find() -> Path:
    """The llama-server to run. Raises with what to do about it when there is none."""
    if chosen := os.environ.get("SKYFALL_LLAMA_SERVER"):
        if not Path(chosen).is_file():
            raise RuntimeMissing(f"SKYFALL_LLAMA_SERVER points to {chosen}, which does not exist.")
        return Path(chosen)
    if found := _find_in(install_dir()):
        return found
    raise RuntimeMissing("llama.cpp is not installed yet. Run Skyfall's setup script again.")


def _download(url: str, to: Path) -> str:
    """Save `url` and return its SHA-256."""
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, to.open("wb") as out:
        while block := response.read(1 << 20):
            digest.update(block)
            out.write(block)
    return digest.hexdigest()


def _unpack(archive: Path, into: Path) -> None:
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            z.extractall(into)
    else:
        with tarfile.open(archive) as t:
            t.extractall(into, filter="data")  # refuses absolute paths, "..", and device files


def install() -> Path:
    """Download, check and unpack the build. Returns its llama-server. Safe to run again."""
    target = install_dir()
    if found := _find_in(target):
        return found
    name, expected = asset()
    target.parent.mkdir(parents=True, exist_ok=True)
    # Unpack beside the target and rename at the end, so a half-finished install is never used.
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive, unpacked = Path(tmp) / name, Path(tmp) / "unpacked"
        actual = _download(_URL.format(build=BUILD, name=name), archive)
        if actual != expected:
            raise RuntimeError(f"{name} does not match its published checksum, so it was not installed (got {actual}).")
        unpacked.mkdir()
        _unpack(archive, unpacked)
        if _find_in(unpacked) is None:
            raise RuntimeError(f"{name} does not contain llama-server.")
        shutil.rmtree(target, ignore_errors=True)
        unpacked.rename(target)
    return _find_in(target)


if __name__ == "__main__":
    print(f"llama.cpp {BUILD}: {install()}")
