"""Just enough statistics to stop a model from over-reading small numbers."""

from __future__ import annotations

from math import sqrt

# Two-sided z for the confidence levels we allow in config. Tabulated on
# purpose: no scipy dependency for three constants.
Z = {0.90: 1.6449, 0.95: 1.9600, 0.99: 2.5758}


def wilson(successes: int, n: int, confidence: float = 0.95) -> tuple[float, float] | None:
    """Wilson score interval for a proportion. None when n == 0.

    Wilson rather than the normal approximation because sales reps often have
    a handful of deals in a window, and at small n the normal interval goes
    below 0 or above 1 and claims more certainty than the data has.
    """
    if n == 0:
        return None
    if confidence not in Z:
        raise ValueError(f"confidence must be one of {sorted(Z)}")
    z = Z[confidence]
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)
