#!/bin/bash
# Set up Skyfall on Linux: Python packages, llama.cpp, and an entry in the app menu.
# Safe to run again, for example after an update. Changes nothing outside your home folder:
# if a system package is missing, it prints the command to install it and stops.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP_ID="dev.skyfall.app"

if ! command -v uv >/dev/null; then
    echo "uv is not installed. See https://docs.astral.sh/uv/getting-started/installation/"
    exit 1
fi

# The oldest system library the ready-made packages work with: Ubuntu 22.04, or 24.04 on ARM.
NEEDED=2.35; [ "$(uname -m)" = aarch64 ] && NEEDED=2.39
GLIBC="$(getconf GNU_LIBC_VERSION 2>/dev/null | cut -d' ' -f2)"
if [ -z "$GLIBC" ] || [ "$(printf '%s\n' "$NEEDED" "$GLIBC" | sort -V | head -1)" != "$NEEDED" ]; then
    echo "Skyfall needs glibc $NEEDED or later; this system has ${GLIBC:-another C library}."
    exit 1
fi

# The same packages under each distribution's names. Qt needs the xcb-cursor library,
# the microphone needs PortAudio, and the graphics card needs the Vulkan loader.
if command -v apt >/dev/null; then
    INSTALL="sudo apt install"
    installed() { dpkg-query -W -f '${Status}' "$1" 2>/dev/null | grep -q "ok installed"; }
    PACKAGES=(libxcb-cursor0 libportaudio2 libvulkan1 speech-dispatcher at-spi2-core)
    X11=(xdotool)
    WAYLAND=(gstreamer1.0-tools gstreamer1.0-pipewire gstreamer1.0-plugins-base)
elif command -v dnf >/dev/null; then
    INSTALL="sudo dnf install"
    installed() { rpm -q "$1" >/dev/null 2>&1; }
    PACKAGES=(xcb-util-cursor portaudio vulkan-loader speech-dispatcher-utils at-spi2-core)
    X11=(xdotool)
    WAYLAND=(gstreamer1 pipewire-gstreamer gstreamer1-plugins-base)
elif command -v pacman >/dev/null; then
    INSTALL="sudo pacman -S"
    installed() { pacman -Q "$1" >/dev/null 2>&1; }
    PACKAGES=(xcb-util-cursor portaudio vulkan-icd-loader speech-dispatcher at-spi2-core)
    X11=(xdotool)
    WAYLAND=(gstreamer gst-plugin-pipewire gst-plugins-base)
else
    INSTALL=""
    PACKAGES=() X11=() WAYLAND=()
    echo "Unknown distribution: see docs/install.md for the system packages Skyfall needs."
fi
if [ "${XDG_SESSION_TYPE:-}" = wayland ] || [ -n "${WAYLAND_DISPLAY:-}" ]; then
    PACKAGES+=(${WAYLAND[@]+"${WAYLAND[@]}"})
else
    PACKAGES+=(${X11[@]+"${X11[@]}"})
fi
MISSING=()
for package in ${PACKAGES[@]+"${PACKAGES[@]}"}; do
    installed "$package" || MISSING+=("$package")
done
if [ ${#MISSING[@]} -gt 0 ]; then
    echo "Install these first, then run this script again:"
    echo "    $INSTALL ${MISSING[*]}"
    exit 1
fi

echo "Installing the Python packages..."
uv sync --project "$ROOT/desktop" --no-dev
PYTHON="$ROOT/desktop/.venv/bin/python"

echo "Installing llama.cpp, which runs the model..."
"$PYTHON" -m skyfall_engine.llama_runtime

DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
"$PYTHON" -m skyfall_desktop.icon "$DATA/icons/hicolor/256x256/apps/$APP_ID.png"
mkdir -p "$DATA/applications"
# In a launcher file, these characters are escaped twice inside the quotes, and % is doubled.
QUOTED="$(printf '%s' "$PYTHON" | sed -e 's/\\/\\\\\\\\/g' -e 's/["`$]/\\\\&/g' -e 's/%/%%/g')"
cat > "$DATA/applications/$APP_ID.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Skyfall
Comment=Tell your computer what to do
Exec="$QUOTED" -m skyfall_desktop
Icon=$APP_ID
Terminal=false
Categories=Utility;Accessibility;
DESKTOP
command -v update-desktop-database >/dev/null && update-desktop-database "$DATA/applications" || true

echo
echo "Done. Open Skyfall from your app menu. The first launch downloads about 4.5 GB of models."
echo "To see what works on this computer:"
echo "    \"$PYTHON\" -m skyfall_desktop --check"
