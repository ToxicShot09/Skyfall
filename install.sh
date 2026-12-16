#!/bin/bash
# Install Skyfall on a Mac or on Linux with one command.
#
# From a copy of the repository:
#     ./install.sh
# Or without one (it is cloned into ~/.skyfall):
#     curl -fsSL https://raw.githubusercontent.com/ToxicShot09/skyfall/main/install.sh | bash
#
# What it does: installs uv if it is missing (into your home folder), fetches the Python
# packages, builds or sets up the app, and downloads the models (about 5 GB) so the first
# launch is quick. It never uses sudo. Safe to run again, for example to update.
#
# Options, as environment variables:
#     SKYFALL_HOME          where to clone the repository (default ~/.skyfall)
#     SKYFALL_INSTALL_DIR   Mac: where to put Skyfall.app (default /Applications, else ~/Applications)
#     SKYFALL_SKIP_MODELS=1 do not download the models now; the first launch will
#     SKYFALL_NO_OPEN=1     Mac: do not open Skyfall at the end
set -euo pipefail

REPO="${SKYFALL_REPO:-https://github.com/ToxicShot09/skyfall.git}"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
fail() { printf '\n%s\n' "$*" >&2; exit 1; }

# --- Which computer is this -------------------------------------------------------------
case "$(uname -s)" in
    Darwin) OS=macos ;;
    Linux) OS=linux ;;
    *) fail "This script is for macOS and Linux. On Windows, run install.ps1 in PowerShell." ;;
esac

if [ "$OS" = macos ]; then
    [ "$(uname -m)" = arm64 ] || fail "Skyfall needs an Apple Silicon Mac (M1 or later)."
    [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || fail "Skyfall needs macOS 14 or later."
    if ! xcode-select -p >/dev/null 2>&1 || ! command -v swift >/dev/null; then
        xcode-select --install >/dev/null 2>&1 || true
        fail "Skyfall is built with Apple's Command Line Tools. A window to install them has opened; when it finishes, run this again."
    fi
    MEMORY_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
    [ "$MEMORY_GB" -ge 16 ] || echo "Note: this Mac has $MEMORY_GB GB of memory. Skyfall is tested with 16 GB and may be slow here."
fi
command -v git >/dev/null || fail "git is not installed. Install it and run this again."

# --- The repository ---------------------------------------------------------------------
# Run from inside a copy, use that copy. Piped from curl, there is none: clone or update one.
HERE=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [ -n "$HERE" ] && [ -f "$HERE/engine/pyproject.toml" ]; then
    ROOT="$HERE"
else
    ROOT="${SKYFALL_HOME:-$HOME/.skyfall}"
    if [ -d "$ROOT/.git" ]; then
        say "Updating Skyfall in $ROOT"
        git -C "$ROOT" pull --ff-only
    else
        say "Downloading Skyfall into $ROOT"
        git clone --depth 1 "$REPO" "$ROOT"
    fi
fi

# --- uv, which manages Python and its packages -------------------------------------------
find_uv() {
    command -v uv 2>/dev/null && return
    for candidate in /opt/homebrew/bin/uv /usr/local/bin/uv "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        [ -x "$candidate" ] && { echo "$candidate"; return; }
    done
    return 1
}
if ! UV="$(find_uv)"; then
    say "Installing uv"
    command -v curl >/dev/null || fail "curl is not installed. Install it, or install uv yourself: https://docs.astral.sh/uv/"
    curl -LsSf https://astral.sh/uv/install.sh | sh
    UV="$(find_uv)" || fail "uv was installed but cannot be found. Open a new terminal and run this again."
fi
export PATH="$(dirname "$UV"):$PATH"

# --- The app ----------------------------------------------------------------------------
if [ "$OS" = macos ]; then
    say "Installing the Python packages"
    uv sync --project "$ROOT/engine"
    PYTHON="$ROOT/engine/.venv/bin/python"

    # macOS ties the Screen Recording and Accessibility permissions to the app's signature.
    # A fixed local identity keeps them when Skyfall is rebuilt or updated.
    say "Building Skyfall.app"
    "$ROOT/scripts/make_signing_identity.sh" || echo "Could not create a signing identity; macOS will ask for permissions again after each update."
    "$ROOT/scripts/make_app.sh"

    DEST="${SKYFALL_INSTALL_DIR:-/Applications}"
    if [ -z "${SKYFALL_INSTALL_DIR:-}" ] && [ ! -w "$DEST" ]; then
        DEST="$HOME/Applications"
    fi
    mkdir -p "$DEST"
    if pgrep -xq Skyfall; then
        echo "Skyfall is running: quit it from its menu bar icon before the new copy is used."
    fi
    rm -rf "$DEST/Skyfall.app"
    ditto "$ROOT/dist/Skyfall.app" "$DEST/Skyfall.app"  # keeps the signature intact
    APP="$DEST/Skyfall.app"
else
    "$ROOT/scripts/setup_linux.sh"
    PYTHON="$ROOT/desktop/.venv/bin/python"
fi

# --- The models --------------------------------------------------------------------------
if [ "${SKYFALL_SKIP_MODELS:-}" = 1 ]; then
    echo "Skipping the models: the first launch will download them (about 5 GB)."
else
    say "Downloading the models (about 5 GB the first time)"
    "$PYTHON" -m skyfall_engine.prefetch
fi

# --- Done ---------------------------------------------------------------------------------
say "Skyfall is installed."
if [ "$OS" = macos ]; then
    cat <<DONE
It is in $DEST. The first time, macOS asks for two permissions in
System Settings > Privacy & Security: Screen Recording and Accessibility.
Grant both, then quit and reopen Skyfall.

Type a task and press Return, or hold the right Option key and speak.
Press Esc twice to stop at any time.
DONE
    if [ "${SKYFALL_NO_OPEN:-}" != 1 ]; then
        open "$APP"
    fi
else
    echo "Open Skyfall from your app menu. Press Esc twice to stop a task at any time."
fi
