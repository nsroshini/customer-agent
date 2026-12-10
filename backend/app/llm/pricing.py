"""Token prices for cost reporting (USD per million tokens).

Used only to report what a run cost (chat results, the evaluation report). It never affects
behaviour. Prices change: LLM_PRICE_INPUT_PER_MTOK / LLM_PRICE_OUTPUT_PER_MTOK override this
table, and a model missing from it reports no cost rather than a guessed one.
"""

# Anthropic first-party API list prices (input, output), checked 2026-12-10.
_PRICES: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
}


def price_for(
    model: str, *, input_override: float | None = None, output_override: float | None = None
) -> tuple[float, float] | None:
    if input_override is not None and output_override is not None:
        return input_override, output_override
    return _PRICES.get(model)


def cost_usd(
    prices: tuple[float, float] | None, prompt_tokens: int, completion_tokens: int
) -> float | None:
    if prices is None:
        return None
    return round((prompt_tokens * prices[0] + completion_tokens * prices[1]) / 1_000_000, 8)
