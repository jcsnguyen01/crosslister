"""Talks to Claude.

Two calls per item:
  1. analyze_item  - Claude looks at every photo + your notes and returns the item
                     details and a title/description for each platform.
  2. suggest_price - text only (no photos, so it's cheap): Claude reads the details
                     plus any eBay comps and suggests a price range.

"Structured outputs" makes Claude answer in an exact JSON shape that we define
below with Pydantic classes, so we never have to fish data out of free text.
"""
import base64
import json
from pathlib import Path
from typing import Literal, Optional

import anthropic
from pydantic import BaseModel, ConfigDict

from ..config import CLAUDE_MODEL, PRICE_PER_M_INPUT, PRICE_PER_M_OUTPUT
from .photos import for_claude


# ---------- The shapes we ask Claude to fill in ----------

Confidence = Literal["high", "medium", "low"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Spec(Strict):
    name: str
    value: str


class Uncertainty(Strict):
    field: str
    reason: str


class PlatformCopy(Strict):
    title: str
    description: str
    hashtags: list[str]
    item_specifics: list[Spec]


class ItemAnalysis(Strict):
    brand: Optional[str]
    brand_confidence: Confidence
    item_type: str
    category: str
    department: Optional[str]
    size: Optional[str]
    size_confidence: Confidence
    color: str
    material: Optional[str]
    condition: Literal["New with tags", "New without tags", "Excellent", "Good", "Fair", "Poor"]
    flaws: list[str]
    measurements: list[str]
    authenticity_note: Optional[str]
    uncertainties: list[Uncertainty]
    ebay_search_query: str
    ebay: PlatformCopy
    depop: PlatformCopy
    grailed: PlatformCopy
    facebook: PlatformCopy


class PriceSuggestion(Strict):
    low: float
    high: float
    suggested: float
    confidence: Confidence
    reasoning: str


# ---------- Prompts ----------

ANALYZE_SYSTEM = """You help one person resell their own clothes and items. You look at their photos and notes and draft listings for eBay, Depop, Grailed and Facebook Marketplace.

Accuracy matters more than sounding confident. A wrong brand, size or authenticity claim gets the seller returns, bad reviews or a policy strike.
- Read brand, size, and material from tags and labels when they are visible. If you can't read it, set the field to null, set its confidence to "low", and add an entry to uncertainties. Never guess a size from how the item looks.
- The seller's notes are ground truth. They override what you think you see.
- Never state or imply an item is authentic. If the item is from a brand that is commonly counterfeited, or something looks off, say so in authenticity_note; otherwise leave it null.
- List every visible flaw (stains, pilling, holes, fading, missing parts) plus any the notes mention, and mention them plainly in each description.
- measurements: only ones that are visible (a tape measure in a photo) or given in the notes, e.g. "Pit to pit: 21 in". Never estimate.
- In descriptions, only write what you know. If there are no measurements, leave measurements out entirely: never write "Measurements: not added yet", "not provided", "ask for measurements" or similar. The same goes for any other unknown detail: skip it rather than saying it's missing.
- uncertainties: anything you're not sure about, with a short reason. The seller will check these by hand.
- Don't make claims about the seller or how they sell: no "smoke-free home", "pet-free", pickup, shipping, bundle deals, returns or offers, unless the notes say so. The seller adds those.
- Hashtags and keywords must be true of this item. Don't use words like "vintage", "Y2K", "rare" or "designer" unless the photos or notes show it.

Per platform:
- ebay: title up to 80 characters, keyword-dense in the order buyers search: brand, item type, key style words, size, color, material. No filler like "L@@K" or "WOW". description: a short opener, then labelled lines for Size, Measurements (only if known), Material, Condition (with flaws). item_specifics: eBay-style name/value pairs only for what you actually know (Brand, Size, Size Type, Color, Material, Department, Type, Style, Pattern, Sleeve Length, Fit, Closure, Theme...). hashtags: [].
- depop: title: "" (Depop has no title). description: casual and friendly, first line is a hook naming the item, include size, condition, flaws, measurements if known. hashtags: up to 5 relevant ones without the '#' symbol. item_specifics: [].
- grailed: title: brand first then a concise designer-focused name, under 60 characters. description: concise, size, measurements (only if known), condition, flaws. hashtags: [], item_specifics: [].
- facebook: title: short and plain, under 60 characters. description: 2 to 4 short plain sentences including size and condition. hashtags: [], item_specifics: [].

ebay_search_query: a short query (3 to 6 words) to find comparable items on eBay, e.g. "Patagonia Better Sweater fleece jacket men". Use the brand if known.

Write in plain US English. Don't use emoji unless it suits Depop."""

PRICE_SYSTEM = """You suggest resale prices in USD for one person selling their own items.

You get the item details and, when available, a list of comparable ACTIVE eBay listings. Active listings are asking prices, not sale prices: items often sell below them, and overpriced listings sit unsold, so weight the lower and middle of the range. Ignore comps that are clearly a different item, size or condition, or that are lots and bundles.
If there are no comps, estimate from your general knowledge and set confidence to "low".
Account for condition and flaws. If the seller mentioned what they paid, you can note it but the market decides the price.
reasoning: 2 to 4 sentences a non-expert can follow: which comps you leaned on, how condition moved the price, and what the low/high ends mean (quick sale vs. patient)."""


# ---------- Calling Claude ----------

class ClaudeError(Exception):
    pass


_client: Optional[anthropic.Anthropic] = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from .env
    return _client


def _strict_schema(model: type[BaseModel]) -> dict:
    """Turn a Pydantic class into a JSON schema where every field is required
    and no extra fields are allowed (what structured outputs expects)."""
    schema = model.model_json_schema()

    def fix(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            for v in node.values():
                fix(v)
        elif isinstance(node, list):
            for v in node:
                fix(v)

    fix(schema)
    return schema


def _ask(system: str, content: list, model: type[BaseModel]):
    """Send one request and return (parsed answer, cost in USD)."""
    try:
        # Streaming avoids timeouts on long answers; get_final_message() waits for the whole thing.
        # fallbacks="default": if the model declines (rare false positive from safety checks),
        # the API automatically retries on a suitable fallback model inside the same call.
        with _get_client().beta.messages.stream(
            model=CLAUDE_MODEL,
            max_tokens=32000,
            system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"format": {"type": "json_schema", "schema": _strict_schema(model)}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError:
        raise ClaudeError("Claude API key missing or invalid. Check ANTHROPIC_API_KEY in your .env file.")
    except anthropic.RateLimitError:
        raise ClaudeError("Claude API rate limit hit. Wait a minute and press Regenerate.")
    except anthropic.APIStatusError as e:
        raise ClaudeError(f"Claude API error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        raise ClaudeError("Couldn't reach the Claude API. Check your internet connection.")
    except TypeError as e:
        if "authentication" in str(e).lower():  # no key set at all
            raise ClaudeError("No Claude API key found. Add ANTHROPIC_API_KEY to your .env file, then restart the app.")
        raise

    cost = (msg.usage.input_tokens * PRICE_PER_M_INPUT + msg.usage.output_tokens * PRICE_PER_M_OUTPUT) / 1_000_000

    if msg.stop_reason == "refusal":
        raise ClaudeError("Claude declined to write this listing. Try adding more detail in the notes.")
    if msg.stop_reason == "max_tokens":
        raise ClaudeError("Claude's answer was cut off. Press Regenerate to try again.")

    text = next((b.text for b in msg.content if b.type == "text"), None)
    if not text:
        raise ClaudeError("Claude returned an empty answer. Press Regenerate to try again.")
    return model.model_validate_json(text), cost


def analyze_item(photo_paths: list[Path], main_index: int, notes: str) -> tuple[ItemAnalysis, float]:
    content: list = []
    for i, path in enumerate(photo_paths):
        label = f"Photo {i + 1}" + (" (main photo)" if i == main_index else "")
        content.append({"type": "text", "text": label})
        content.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.standard_b64encode(for_claude(path)).decode(),
            },
        })
    content.append({
        "type": "text",
        "text": "Seller's notes:\n" + (notes.strip() or "(none)") + "\n\nDraft the listings.",
    })
    return _ask(ANALYZE_SYSTEM, content, ItemAnalysis)


def suggest_price(analysis: dict, notes: str, comps: list[dict], comps_note: str) -> tuple[PriceSuggestion, float]:
    details = {k: v for k, v in analysis.items() if k not in ("ebay", "depop", "grailed", "facebook")}
    if comps:
        comp_lines = "\n".join(
            f"- ${c['price']} | {c.get('condition') or 'condition n/a'} | {c['title']}" for c in comps
        )
    else:
        comp_lines = f"(none: {comps_note})"
    text = (
        "Item details:\n" + json.dumps(details, indent=2)
        + "\n\nSeller's notes:\n" + (notes.strip() or "(none)")
        + "\n\nComparable active eBay listings:\n" + comp_lines
    )
    return _ask(PRICE_SYSTEM, [{"type": "text", "text": text}], PriceSuggestion)
