import pytest
from PIL import Image

from skyfall_desktop.icon import SIZES, app_icon, draw, mark, save


@pytest.mark.parametrize("size", SIZES)
def test_the_icon_is_drawn_at_every_size(size):
    image = draw(size)
    assert image.pixelColor(size // 2, size // 2).name() == "#ffffff"  # the solid middle square
    assert image.pixelColor(size // 2, size // 10).name() == "#111111"  # the tile around the mark
    assert image.pixelColor(0, 0).alpha() < 255  # its rounded corner


def test_the_mark_suits_light_and_dark_windows(qt):
    for dark, colour in ((False, "#111111"), (True, "#ffffff")):
        pixmap = mark(18, dark, ratio=2)
        image = pixmap.toImage()
        assert (pixmap.width(), pixmap.devicePixelRatio()) == (36, 2)
        assert image.pixelColor(18, 18).name() == colour
        assert image.pixelColor(0, 0).alpha() == 0


def same(picture, size):
    drawn = draw(size)
    return picture.convert("RGBA").tobytes() == bytes(drawn.constBits())


def test_the_windows_icon_file_holds_every_size(tmp_path):
    path = tmp_path / "new folder" / "skyfall.ico"
    save(str(path))
    with Image.open(path) as icon:
        assert icon.info["sizes"] == {(size, size) for size in SIZES}
        assert [size for size in SIZES if not same(icon.ico.getimage((size, size)), size)] == []


def test_the_linux_icon_file_is_one_large_picture(tmp_path):
    save(str(tmp_path / "skyfall.png"))
    with Image.open(tmp_path / "skyfall.png") as icon:
        assert (icon.format, icon.size) == ("PNG", (256, 256))
        assert same(icon, 256)


def test_the_app_icon_has_every_size(qt):
    assert {size.width() for size in app_icon().availableSizes()} == set(SIZES)
