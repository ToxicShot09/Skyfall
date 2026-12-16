#!/bin/bash
# Rebuild the icon files made from the drawings in assets/. Run it on a Mac after changing a drawing,
# and commit the result: the builds use the finished files and do not need this script.
# Needs rsvg-convert (brew install librsvg).
set -euo pipefail

ASSETS="$(cd "$(dirname "$0")/.." && pwd)/assets"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
SET="$WORK/Skyfall.iconset"
mkdir "$SET"

# Draw one of the drawings (120 units wide) with that many units of space added on each side.
draw() {  # drawing, space, pixels, file
    local width; width="$(echo "120 + 2 * $2" | bc)"
    sed "s/viewBox=\"0 0 120 120\"/viewBox=\"$(echo "-1 * $2" | bc) $(echo "-1 * $2" | bc) $width $width\"/" "$ASSETS/$1.svg" |
        rsvg-convert -w "$3" -h "$3" -o "$SET/$4.png"
}
# Mac icons have a margin: 100 of 1024 pixels, and one of 16 at the smallest sizes.
# The smaller the icon, the fewer squares its drawing has.
draw favicon-16 8.571 16 icon_16x16
draw favicon 8.571 32 icon_16x16@2x
draw favicon 8.571 32 icon_32x32
draw skyfall-app-icon 14.563 64 icon_32x32@2x
for size in 128 256 512; do
    draw skyfall-app-icon 14.563 $size "icon_${size}x${size}"
    draw skyfall-app-icon 14.563 $((size * 2)) "icon_${size}x${size}@2x"
done
iconutil --convert icns "$SET" --output "$ASSETS/Skyfall.icns"

# Trimmed by 3 units a side, so that at 18 points the outer square's edges fall on whole pixels.
sed 's/viewBox="0 0 120 120"/viewBox="3 3 114 114"/' "$ASSETS/skyfall-mark-small.svg" | rsvg-convert --format pdf -o "$ASSETS/MenuBarIcon.pdf"

# The Windows and Linux app draws its icon from its own copies.
COPIES="$ASSETS/../desktop/skyfall_desktop/assets"
mkdir -p "$COPIES"
cp "$ASSETS"/{skyfall-app-icon,favicon,favicon-16,skyfall-mark-small,skyfall-mark-small-white}.svg "$COPIES/"
