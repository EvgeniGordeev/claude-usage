"""
Anthropic API pricing — single source of truth for both the Python CLI cost
calculator and the JavaScript dashboard.

USD per million tokens. Updated June 2026.
Source: https://claude.com/pricing#api
"""

PRICING_AS_OF = "June 2026"
PRICING_URL = "https://claude.com/pricing#api"

PRICING = {
    # Fable / Mythos — Anthropic's most capable class, priced at 2x Opus.
    # (Mythos 5 shares Fable 5's pricing; Project-Glasswing access only.)
    "claude-fable-5":    {"input": 10.00, "output": 50.00, "cache_read": 1.00, "cache_write": 12.50},
    "claude-mythos-5":   {"input": 10.00, "output": 50.00, "cache_read": 1.00, "cache_write": 12.50},
    "claude-opus-4-8":   {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-7":   {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-6":   {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-5":   {"input": 5.00, "output": 25.00, "cache_read": 0.50, "cache_write": 6.25},
    "claude-sonnet-4-7": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-sonnet-4-6": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-sonnet-4-5": {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_write": 3.75},
    "claude-haiku-4-7":  {"input": 1.00, "output":  5.00, "cache_read": 0.10, "cache_write": 1.25},
    "claude-haiku-4-6":  {"input": 1.00, "output":  5.00, "cache_read": 0.10, "cache_write": 1.25},
    "claude-haiku-4-5":  {"input": 1.00, "output":  5.00, "cache_read": 0.10, "cache_write": 1.25},
}

# Latest released model per family: shown in the dashboard's API Pricing card
# and used as the price for the keyword fallback in get_pricing(). (The
# sonnet-4-7 / haiku-4-7 rows above are forward-compat placeholders, not
# released models.)
LATEST_MODELS = {
    "Fable":  "claude-fable-5",
    "Opus":   "claude-opus-4-8",
    "Sonnet": "claude-sonnet-4-6",
    "Haiku":  "claude-haiku-4-5",
}


def get_pricing(model):
    """Look up per-MTok pricing for a model name.

    Tries exact match, then prefix match, then keyword fallback (any name
    containing 'fable'/'mythos'/'opus'/'sonnet'/'haiku' falls back to that
    family's reference price).
    Returns None for unknown / non-Anthropic models so callers can show 'n/a'.
    """
    if not model:
        return None
    if model in PRICING:
        return PRICING[model]
    for key in PRICING:
        if model.startswith(key):
            return PRICING[key]
    m = model.lower()
    if "fable" in m or "mythos" in m:
        return PRICING[LATEST_MODELS["Fable"]]
    if "opus" in m:
        return PRICING[LATEST_MODELS["Opus"]]
    if "sonnet" in m:
        return PRICING[LATEST_MODELS["Sonnet"]]
    if "haiku" in m:
        return PRICING[LATEST_MODELS["Haiku"]]
    return None


def pricing_meta():
    """Display metadata for the dashboard's API Pricing card (JSON-safe)."""
    return {
        "as_of": PRICING_AS_OF,
        "url": PRICING_URL,
        "latest": [{"family": f, "model": m} for f, m in LATEST_MODELS.items()],
    }


def calc_cost(model, inp, out, cache_read, cache_creation):
    """Cost in USD for one batch of token usage. Returns 0 for unknown models."""
    p = get_pricing(model)
    if p is None:
        return 0.0
    return (
        (inp or 0)            * p["input"]       / 1_000_000
        + (out or 0)          * p["output"]      / 1_000_000
        + (cache_read or 0)   * p["cache_read"]  / 1_000_000
        + (cache_creation or 0) * p["cache_write"] / 1_000_000
    )
