"""How much could an average change with a different set of questions?"""

import random


def bootstrap_ci(
    values: list[float], samples: int = 10_000, seed: int = 0
) -> tuple[float, float]:
    """Return the (low, high) 95% interval for the mean of values."""
    if not values:
        raise ValueError("values must not be empty")

    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(samples))

    low = means[int(0.025 * samples)]
    high = means[int(0.975 * samples)]
    return (low, high)
