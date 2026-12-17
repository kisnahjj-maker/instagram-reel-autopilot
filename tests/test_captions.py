"""Caption generator: deterministic, bounded, sensible."""
from __future__ import annotations

from app.models import Brief
from app.services.captions import generate_caption


def _brief(**kw) -> Brief:
    d = dict(id=1, title="Handmade Copper Bottle",
             description="Keeps water cool 24 hours.", price="₹899",
             cta="Order now", template="bold")
    d.update(kw)
    return Brief(**d)


def test_deterministic_output():
    c1, h1 = generate_caption(_brief())
    c2, h2 = generate_caption(_brief())
    assert c1 == c2
    assert h1 == h2


def test_contains_key_elements():
    caption, hashtags = generate_caption(_brief())
    assert "Handmade Copper Bottle" in caption
    assert "₹899" in caption
    assert "Order now" in caption
    assert hashtags.startswith("#")
    assert hashtags.count("#") <= 30  # IG hard limit


def test_fallbacks_when_fields_missing():
    caption, _ = generate_caption(_brief(price=None, cta=None, description=""))
    assert "DM to order" in caption or "Only" not in caption
    assert "link in bio" in caption.lower() or "order" in caption.lower()


def test_theme_hashtags_detected():
    _, tags = generate_caption(_brief(description="Delicious snack recipe masala"))
    assert any(t in tags for t in ("foodie", "yum", "instafood"))


def test_no_control_chars_or_huge_output():
    caption, _ = generate_caption(
        _brief(title="Weird\x00\x01 title   with\n\n\nspacing")
    )
    assert "\x00" not in caption
    assert len(caption) <= 2200  # IG caption limit
