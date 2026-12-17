"""Deterministic, template-based caption + hashtag generator.

Pluggable: implement CaptionsProvider and set CAPTION_PROVIDER in config to
swap in an LLM later. Default is fully deterministic — no external calls.
"""
from __future__ import annotations

import hashlib
import re

from app.models import Brief

# Hashtag pools keyed by detected theme. Keep them brand-safe and generic.
_COMMON = ["reels", "reel", "viralreels", "trending", "shopnow", "newarrival", "musthave"]
_DEALS = ["sale", "deals", "discount", "offeroftheday", "pricealert", "budgetfind"]
_FOOD = ["foodie", "foodstagram", "yum", "instafood", "homemade"]
_FASHION = ["fashion", "styleinspo", "ootd", "fashiondaily", "wearitwell"]
_BEAUTY = ["beauty", "skincare", "glowup", "beautycare", "selfcare"]
_TECH = ["tech", "gadgets", "technews", "smartgadget", "innovation"]
_HOME = ["homedecor", "homeinspo", "interiordesign", "cozyhome", "homegoods"]

_THEME_PATTERNS: list[tuple[str, list[str]]] = [
    (r"\b(food|snack|taste|recipe|spice|chutney|masala|drink|coffee|tea)\b", _FOOD),
    (r"\b(fashion|shirt|dress|kurta|saree|shoe|wear|style|cloth)\b", _FASHION),
    (r"\b(skin|face|hair|beauty|glow|cosmetic|serum|cream)\b", _BEAUTY),
    (r"\b(phone|gadget|tech|device|wireless|earbuds|camera|software)\b", _TECH),
    (r"\b(home|decor|kitchen|furniture|lamp|cushion|interior)\b", _HOME),
    (r"\b(offer|sale|discount|deal|price|rs\.?|₹|\$|cheap|budget)\b", _DEALS),
]

_CAPTION_TEMPLATES = [
    "{title}\n\n{description}\n\n💰 {price_line}\n👉 {cta}",
    "Meet {title}. ✨\n\n{description}\n\n{price_line}\n\n{cta} ↓",
    "{title} — just dropped.\n\n{description}\n\n{price_line}\n{cta}",
    "Why everyone's talking about {title} 👀\n\n{description}\n\n{price_line}\n\n{cta}",
]

_CTA_FALLBACK = "Tap the link in bio to order yours today"
_MAX_HASHTAGS = 30


def _theme_tags(text: str) -> list[str]:
    tags: list[str] = []
    lowered = text.lower()
    for pattern, pool in _THEME_PATTERNS:
        if re.search(pattern, lowered):
            tags.extend(pool)
    return tags


def _slug_tags(title: str, n: int = 3) -> list[str]:
    words = re.sub(r"[^a-z0-9\s]", "", title.lower()).split()
    return [w for w in words if len(w) > 2][:n]


def _pick_hashtags(brief: Brief, seed_text: str) -> list[str]:
    """Deterministic selection: same brief always yields the same hashtags."""
    tags: list[str] = []
    tags.extend(_slug_tags(brief.title))
    tags.extend(_theme_tags(seed_text))
    tags.extend(_COMMON)
    # Deterministic rotation of the common pool based on the brief id/title.
    digest = hashlib.sha256(f"{brief.id}:{brief.title}".encode()).digest()
    rot = digest[0] % len(_COMMON)
    tags = tags + _COMMON[rot:] + _COMMON[:rot]
    seen: set[str] = set()
    ordered: list[str] = []
    for t in tags:
        t = re.sub(r"[^a-z0-9]", "", t.lower())
        if t and t not in seen:
            seen.add(t)
            ordered.append(t)
    return ordered[:_MAX_HASHTAGS]


def _hashtags_line(tags: list[str]) -> str:
    return " ".join(f"#{t}" for t in tags)


def _scrub(text: str, max_len: int = 500) -> str:
    """Strip control characters that must never reach a caption."""
    return "".join(ch for ch in text if ch == "\n" or ord(ch) >= 32)[:max_len].strip()


def generate_caption(brief: Brief) -> tuple[str, str]:
    """Return (caption_with_hashtags, hashtags_only)."""
    title = _scrub(brief.title) or "New arrival"
    description = _scrub(brief.description or "", 900) or (
        "Limited stock available — grab yours before it's gone."
    )
    price_line = f"Only {_scrub(brief.price, 60)}" if brief.price else "DM to order"
    cta = _scrub(brief.cta or "", 120) or _CTA_FALLBACK

    seed = f"{title} {description} {brief.price or ''} {brief.cta or ''}"
    idx = int(hashlib.sha256(seed.encode()).hexdigest(), 16) % len(_CAPTION_TEMPLATES)
    body = _CAPTION_TEMPLATES[idx].format(
        title=title, description=description, price_line=price_line, cta=cta
    )

    tags = _pick_hashtags(brief, seed)
    hashtags = _hashtags_line(tags)
    caption = f"{body}\n\n{hashtags}"
    return caption, hashtags


class CaptionsProvider:
    """Interface for pluggable providers (template now, LLM later — TODO)."""

    def generate(self, brief: Brief) -> tuple[str, str]:  # pragma: no cover - interface
        raise NotImplementedError


class TemplateCaptionsProvider(CaptionsProvider):
    def generate(self, brief: Brief) -> tuple[str, str]:
        return generate_caption(brief)


def get_provider() -> CaptionsProvider:
    # config.CAPTION_PROVIDER reserved for a future "llm" implementation.
    return TemplateCaptionsProvider()
