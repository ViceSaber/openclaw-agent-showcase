#!/usr/bin/env python3
"""
Public-safe token cost estimator for AI workflow demos.

This script is intentionally simple and uses placeholder pricing values.
Replace the sample rates with public-safe example numbers if needed.
"""

from dataclasses import dataclass


@dataclass
class Pricing:
    name: str
    input_per_million: float
    output_per_million: float


PRICING_TABLE = {
    "default": Pricing(name="default", input_per_million=0.50, output_per_million=1.50),
    "premium": Pricing(name="premium", input_per_million=3.00, output_per_million=15.00),
    "utility": Pricing(name="utility", input_per_million=0.20, output_per_million=0.80),
    "fallback": Pricing(name="fallback", input_per_million=0.30, output_per_million=1.00),
}


def estimate_cost(input_tokens: int, output_tokens: int, pricing: Pricing) -> float:
    input_cost = (input_tokens / 1_000_000) * pricing.input_per_million
    output_cost = (output_tokens / 1_000_000) * pricing.output_per_million
    return input_cost + output_cost


def format_usd(value: float) -> str:
    return f"${value:.6f}"


def main() -> None:
    print("=== Token Cost Estimator ===")
    model_tier = input("Model tier [default/premium/utility/fallback]: ").strip().lower()
    if model_tier not in PRICING_TABLE:
        raise SystemExit(f"Unknown model tier: {model_tier}")

    try:
        input_tokens = int(input("Input tokens: ").strip())
        output_tokens = int(input("Output tokens: ").strip())
        calls = int(input("Number of calls [default 1]: ").strip() or "1")
    except ValueError:
        raise SystemExit("Please enter valid integer token counts.")

    pricing = PRICING_TABLE[model_tier]
    single_cost = estimate_cost(input_tokens, output_tokens, pricing)
    total_cost = single_cost * calls

    print()
    print(f"Tier: {pricing.name}")
    print(f"Single call cost: {format_usd(single_cost)}")
    print(f"Total cost ({calls} calls): {format_usd(total_cost)}")

    avg_tokens = input_tokens + output_tokens
    print(f"Average tokens / call: {avg_tokens}")
    print(f"Estimated tokens / all calls: {avg_tokens * calls}")


if __name__ == "__main__":
    main()
