"""
API pricing: the single source of truth for the Python CLI cost calculator
and the JavaScript dashboard (dashboard.render_html injects PRICING and
OPENAI_PRICING into the page as JSON, so the two can never drift).

USD per million tokens. The resolution logic (get_pricing / calc_cost) is
mirrored in JS as getPricing / calcCost in dashboard.HTML_TEMPLATE; keep the
tiers and family fallbacks identical.
"""

import re

from scanner import CODEX_LONG_CONTEXT_THRESHOLD

PRICING_AS_OF = "December 2026"
PRICING_URL = "https://claude.com/pricing#api"

PRICING = {
    # Anthropic API prices per million tokens, from
    # https://platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-01).
    # cache_write is the 5-minute-TTL write (1.25x input); 1-hour-TTL writes are
    # billed at 2x input, see calc_cost. Cache reads are 0.1x input except where
    # Anthropic set them lower: 0.025x on Fable/Mythos 5.1 and 5.2, 0.05x on
    # Opus 5.5 and Sonnet 5.5. get_pricing picks the longest matching prefix, so
    # "claude-opus-5-5-20261001" resolves to Opus 5.5, never to Opus 5.
    "claude-fable-5-2":  {"input":  8.00, "output": 40.00, "cache_read": 0.20, "cache_write": 10.00},
    "claude-mythos-5-2": {"input":  8.00, "output": 40.00, "cache_read": 0.20, "cache_write": 10.00},
    "claude-fable-5-1":  {"input": 10.00, "output": 50.00, "cache_read": 0.25, "cache_write": 12.50},
    "claude-mythos-5-1": {"input": 10.00, "output": 50.00, "cache_read": 0.25, "cache_write": 12.50},
    "claude-fable-5":    {"input": 10.00, "output": 50.00, "cache_read": 1.00, "cache_write": 12.50},
    "claude-mythos-5":   {"input": 10.00, "output": 50.00, "cache_read": 1.00, "cache_write": 12.50},
    "claude-opus-5-5":   {"input":  4.00, "output": 20.00, "cache_read": 0.20, "cache_write":  5.00},
    "claude-opus-5":     {"input":  5.00, "output": 25.00, "cache_read": 0.50, "cache_write":  6.25},
    "claude-opus-4-8":   {"input":  5.00, "output": 25.00, "cache_read": 0.50, "cache_write":  6.25},
    "claude-opus-4-7":   {"input":  5.00, "output": 25.00, "cache_read": 0.50, "cache_write":  6.25},
    "claude-opus-4-6":   {"input":  5.00, "output": 25.00, "cache_read": 0.50, "cache_write":  6.25},
    "claude-opus-4-5":   {"input":  5.00, "output": 25.00, "cache_read": 0.50, "cache_write":  6.25},
    "claude-sonnet-5-5": {"input":  2.00, "output": 10.00, "cache_read": 0.10, "cache_write":  2.50},
    # Sonnet 5's launch price became its standard price (the $3/$15 step-up was cancelled).
    "claude-sonnet-5":   {"input":  2.00, "output": 10.00, "cache_read": 0.20, "cache_write":  2.50},
    "claude-sonnet-4-7": {"input":  3.00, "output": 15.00, "cache_read": 0.30, "cache_write":  3.75},
    "claude-sonnet-4-6": {"input":  3.00, "output": 15.00, "cache_read": 0.30, "cache_write":  3.75},
    "claude-sonnet-4-5": {"input":  3.00, "output": 15.00, "cache_read": 0.30, "cache_write":  3.75},
    # Haiku 5.5 costs 5x more for a request whose prompt is over 100K tokens.
    # That needs each request's prompt size, which the aggregated rows here
    # don't keep, so this is the up-to-100K price and long Haiku prompts are
    # underestimated.
    "claude-haiku-5-5":  {"input":  0.10, "output":  0.50, "cache_read": 0.01, "cache_write":  0.125},
    "claude-haiku-4-7":  {"input":  1.00, "output":  5.00, "cache_read": 0.10, "cache_write":  1.25},
    "claude-haiku-4-6":  {"input":  1.00, "output":  5.00, "cache_read": 0.10, "cache_write":  1.25},
    "claude-haiku-4-5":  {"input":  1.00, "output":  5.00, "cache_read": 0.10, "cache_write":  1.25},
}

# OpenAI Standard API prices per million tokens, short then long, from
# https://developers.openai.com/api/docs/pricing (checked 2026-12-01).
# Historical presets also use https://developers.openai.com/api/docs/models/
# model pages. Daybreak Blue and Red use their documented default snapshots,
# gpt-5.6-sol and gpt-5.6-cyber, respectively.
# Reasoning is already included in output. Writes use the 30-minute rate
# because rollouts omit TTL (no writes observed in the sampled responses).
# Long rates apply to the entire request above 272,000 input tokens, including
# cache. A single price row means no long tier. Unlisted write rates add $0.
OPENAI_PRICING = {
    "gpt-6.2-astra": (
        {"input": 8, "cache_read": 0.4, "output": 40, "cache_write": 10, "cache_write_12h": 20},
        {"input": 16, "cache_read": 0.8, "output": 60, "cache_write": 20, "cache_write_12h": 40},
    ),
    "gpt-6.2-sol": (
        {"input": 2, "cache_read": 0.1, "output": 10, "cache_write": 2.5, "cache_write_12h": 5},
        {"input": 4, "cache_read": 0.2, "output": 15, "cache_write": 5, "cache_write_12h": 10},
    ),
    "gpt-6.1-sol": (
        {"input": 2, "cache_read": 0.1, "output": 10, "cache_write": 2.5, "cache_write_12h": 5},
        {"input": 4, "cache_read": 0.2, "output": 15, "cache_write": 5, "cache_write_12h": 10},
    ),
    "gpt-6.1-terra": (
        {"input": 1, "cache_read": 0.05, "output": 5, "cache_write": 1.25, "cache_write_12h": 2.5},
        {"input": 2, "cache_read": 0.1, "output": 7.5, "cache_write": 2.5, "cache_write_12h": 5},
    ),
    "gpt-6-astra": (
        {"input": 10, "cache_read": 1, "output": 50, "cache_write": 12.5, "cache_write_12h": 25},
        {"input": 20, "cache_read": 2, "output": 75, "cache_write": 25, "cache_write_12h": 50},
    ),
    "gpt-6-sol": (
        {"input": 2, "cache_read": 0.2, "output": 10, "cache_write": 2.5, "cache_write_12h": 5},
        {"input": 4, "cache_read": 0.4, "output": 15, "cache_write": 5, "cache_write_12h": 10},
    ),
    "gpt-6-luna": (
        {"input": 0.1, "cache_read": 0.01, "output": 0.5, "cache_write": 0.125, "cache_write_12h": 0.25},
        {"input": 0.2, "cache_read": 0.02, "output": 0.75, "cache_write": 0.25, "cache_write_12h": 0.5},
    ),
    "gpt-5.6-sol": (
        {"input": 4, "cache_read": 0.4, "output": 20, "cache_write": 5, "cache_write_12h": 10},
        {"input": 8, "cache_read": 0.8, "output": 30, "cache_write": 10, "cache_write_12h": 20},
    ),
    "gpt-daybreak-blue-latest": (
        {"input": 4, "cache_read": 0.4, "output": 20, "cache_write": 5, "cache_write_12h": 10},
        {"input": 8, "cache_read": 0.8, "output": 30, "cache_write": 10, "cache_write_12h": 20},
    ),
    "gpt-daybreak-red-latest": (
        {"input": 12.5, "cache_read": 1.25, "output": 75, "cache_write": 15.625, "cache_write_12h": 31.25},
    ),
    "gpt-5.6-terra": (
        {"input": 2, "cache_read": 0.2, "output": 12, "cache_write": 2.5, "cache_write_12h": 5},
        {"input": 4, "cache_read": 0.4, "output": 18, "cache_write": 5, "cache_write_12h": 10},
    ),
    "gpt-5.6-luna": (
        {"input": 0.2, "cache_read": 0.02, "output": 1.2, "cache_write": 0.25, "cache_write_12h": 0.5},
        {"input": 0.4, "cache_read": 0.04, "output": 1.8, "cache_write": 0.5, "cache_write_12h": 1},
    ),
    "gpt-5.5": (
        {"input": 5, "cache_read": 0.5, "output": 30, "cache_write": 0},
        {"input": 10, "cache_read": 1, "output": 45, "cache_write": 0},
    ),
    "gpt-5.4": (
        {"input": 2.5, "cache_read": 0.25, "output": 15, "cache_write": 0},
        {"input": 5, "cache_read": 0.5, "output": 22.5, "cache_write": 0},
    ),
    "gpt-5.4-mini": ({"input": 0.75, "cache_read": 0.075, "output": 4.5, "cache_write": 0},),
    "gpt-5.4-nano": ({"input": 0.2, "cache_read": 0.02, "output": 1.25, "cache_write": 0},),
    "gpt-5.3-codex": ({"input": 1.75, "cache_read": 0.175, "output": 14, "cache_write": 0},),
    "gpt-5.2-codex": ({"input": 1.75, "cache_read": 0.175, "output": 14, "cache_write": 0},),
    "gpt-5.2": ({"input": 1.75, "cache_read": 0.175, "output": 14, "cache_write": 0},),
    "gpt-5.1-codex": ({"input": 1.25, "cache_read": 0.125, "output": 10, "cache_write": 0},),
    "gpt-5.1-codex-max": ({"input": 1.25, "cache_read": 0.125, "output": 10, "cache_write": 0},),
    "gpt-5.1-codex-mini": ({"input": 0.25, "cache_read": 0.025, "output": 2, "cache_write": 0},),
    "gpt-5.1": ({"input": 1.25, "cache_read": 0.125, "output": 10, "cache_write": 0},),
    "gpt-5-codex": ({"input": 1.25, "cache_read": 0.125, "output": 10, "cache_write": 0},),
    "gpt-5": ({"input": 1.25, "cache_read": 0.125, "output": 10, "cache_write": 0},),
    "gpt-5-mini": ({"input": 0.25, "cache_read": 0.025, "output": 2, "cache_write": 0},),
    "gpt-5-nano": ({"input": 0.05, "cache_read": 0.005, "output": 0.4, "cache_write": 0},),
    "gpt-4.1": ({"input": 2, "cache_read": 0.5, "output": 8, "cache_write": 0},),
    "codex-mini-latest": ({"input": 1.5, "cache_read": 0.375, "output": 6, "cache_write": 0},),
    "o3": ({"input": 2, "cache_read": 0.5, "output": 8, "cache_write": 0},),
    "o4-mini": ({"input": 1.1, "cache_read": 0.275, "output": 4.4, "cache_write": 0},),
}


def get_pricing(model, long_context=False, source=None):
    if not model:
        return None
    if source != "claude":
        prices = OPENAI_PRICING.get(model)
        if prices is None:
            # Only a dated snapshot inherits a GPT base price. In particular
            # "-codex" and "-pro" suffixes can identify different models.
            base = re.sub(r"-[0-9]{4}(?:-[0-9]{2}-[0-9]{2}|[0-9]{4})$", "", model)
            prices = OPENAI_PRICING.get(base)
        if prices:
            return prices[int(bool(long_context) and len(prices) == 2)]
    if source == "codex" or re.search(r"(^|[/.:_-])gpt", model, re.I):
        return None
    if model in PRICING:
        return PRICING[model]
    # Longest key the id starts with, ending at a boundary: handles date-suffixed
    # ids, keeps "claude-sonnet-5-5-..." off the shorter "claude-sonnet-5" key,
    # and keeps "claude-fable-5-20260601" (Fable 5 + date) off "claude-fable-5-2".
    prefixes = [key for key in PRICING
                if model.startswith(key) and not model[len(key):len(key) + 1].isalnum()]
    if prefixes:
        return PRICING[max(prefixes, key=len)]
    # Substring fallback: match model family by keyword
    m = model.lower()
    if "fable" in m or "mythos" in m:
        return PRICING["claude-fable-5"]
    if "opus" in m:
        return PRICING["claude-opus-4-8"]
    if "sonnet" in m:
        return PRICING["claude-sonnet-4-6"]
    if "haiku" in m:
        return PRICING["claude-haiku-4-5"]
    return None

# Anthropic bills cache writes at 1.25x base input for the 5-minute TTL and 2x
# for the 1-hour TTL. "cache_write" in PRICING is the 5-minute rate.
CACHE_WRITE_1H_MULTIPLIER = 2.0


def calc_cost(model, inp, out, cache_read, cache_creation, cache_creation_1h=0,
              *, long_context=None, source=None):
    """Cost in USD.

    ``cache_creation`` is the total cache-creation tokens and
    ``cache_creation_1h`` the portion written with a 1-hour TTL, so the
    5-minute portion is the difference. Callers that omit
    ``cache_creation_1h`` bill the whole bucket at the 5-minute rate, which
    preserves the previous behaviour for rows recorded before the split.
    """
    if long_context is None:
        long_context = inp + cache_read + cache_creation > CODEX_LONG_CONTEXT_THRESHOLD
    p = get_pricing(model, long_context, source)
    if not p:
        return 0.0
    cache_creation_1h = max(0, min(cache_creation_1h, cache_creation))
    if cache_creation_1h and (source == "codex" or (source is None and get_pricing(model, source="codex"))):
        cache_creation_1h = 0
    cache_creation_5m = cache_creation - cache_creation_1h
    return (
        inp               * p["input"]       / 1_000_000 +
        out               * p["output"]      / 1_000_000 +
        cache_read        * p["cache_read"]  / 1_000_000 +
        cache_creation_5m * p["cache_write"] / 1_000_000 +
        cache_creation_1h * p["input"] * CACHE_WRITE_1H_MULTIPLIER / 1_000_000
    )


# Latest released Claude model per family, shown in the dashboard's API
# Pricing card. (The family fallbacks in get_pricing deliberately stay on the
# older reference models; this list is display-only.)
LATEST_MODELS = {
    "Fable":  "claude-fable-5-2",
    "Opus":   "claude-opus-5-5",
    "Sonnet": "claude-sonnet-5-5",
    "Haiku":  "claude-haiku-5-5",
}


def pricing_meta():
    """Display metadata for the dashboard's API Pricing card (JSON-safe)."""
    return {
        "as_of": PRICING_AS_OF,
        "url": PRICING_URL,
        "latest": [{"family": f, "model": m} for f, m in LATEST_MODELS.items()],
    }
