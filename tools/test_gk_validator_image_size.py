"""general-knowledge's validator: card pictures may be 512 px, deck images stay at 256 (owner 2026-12-18)."""
import importlib.util
from pathlib import Path

from PIL import Image

SPEC = importlib.util.spec_from_file_location("gk_validate", Path(__file__).parents[1] / "general-knowledge" / "validate_course.py")
gk = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gk)


class _Report:
    def __init__(self):
        self.errors = []

    def error(self, msg):
        self.errors.append(msg)


def _png(tmp_path, name, size):
    p = tmp_path / name
    Image.new("RGB", (size, size), "white").save(p)
    return str(p)


def test_a_512_px_card_picture_is_allowed(tmp_path):
    r = _Report()
    gk._check_image_size(_png(tmp_path, "a.png", 512), "photo", r, max_width=gk.MAX_CARD_IMAGE_DIMENSION)
    assert r.errors == []


def test_a_513_px_card_picture_and_a_257_px_deck_image_are_rejected(tmp_path):
    r = _Report()
    gk._check_image_size(_png(tmp_path, "b.png", 513), "photo", r, max_width=gk.MAX_CARD_IMAGE_DIMENSION)
    gk._check_image_size(_png(tmp_path, "unit1.png", 257), "deck", r)
    assert len(r.errors) == 2
