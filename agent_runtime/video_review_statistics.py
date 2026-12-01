"""Small deterministic statistics for multi-reviewer agreement reports."""

from __future__ import annotations

import math

_Z_95 = 1.959963984540054


def wilson_interval(
    successes: int, total: int, *, confidence: float = 0.95
) -> dict[str, float] | None:
    if isinstance(successes, bool) or isinstance(total, bool):
        raise ValueError("successes/total 必须是整数。")
    if not isinstance(successes, int) or not isinstance(total, int):
        raise ValueError("successes/total 必须是整数。")
    if total < 0 or not 0 <= successes <= total:
        raise ValueError("successes 必须在 0 到 total 之间。")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        raise ValueError("confidence 必须是数字。")
    if not 0 < confidence < 1:
        raise ValueError("confidence 必须在 0 到 1 之间。")
    if total == 0:
        return None
    z = _Z_95 if confidence == 0.95 else _normal_quantile((1 + confidence) / 2)
    proportion = successes / total
    denominator = 1 + z * z / total
    center = (proportion + z * z / (2 * total)) / denominator
    margin = (
        z
        * math.sqrt(proportion * (1 - proportion) / total + z * z / (4 * total * total))
        / denominator
    )
    return {"lower": max(0.0, center - margin), "upper": min(1.0, center + margin)}


def _normal_quantile(probability: float) -> float:
    inverse = 0.5
    low, high = -10.0, 10.0
    for _ in range(80):
        value = 0.5 * (1 + math.erf(inverse / math.sqrt(2)))
        if value < probability:
            low = inverse
        else:
            high = inverse
        inverse = 0.5 * (low + high)
    return inverse


def fleiss_kappa_from_counts(counts: list[int]) -> float | None:
    if not isinstance(counts, list) or any(
        isinstance(value, bool) or not isinstance(value, int) or value < 0
        for value in counts
    ):
        raise ValueError("counts 必须是非负整数数组。")
    total = sum(counts)
    if total < 2:
        return None
    observed = (sum(value * value for value in counts) - total) / (total * (total - 1))
    expected = sum((value / total) ** 2 for value in counts)
    if math.isclose(expected, 1.0, abs_tol=1e-15):
        return 1.0
    return (observed - expected) / (1 - expected)


def _validate_event_counts(event_counts: list[list[int]]) -> None:
    if not isinstance(event_counts, list):
        raise ValueError("event_counts 必须是非负整数数组的数组。")
    for counts in event_counts:
        if not isinstance(counts, list) or any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0
            for value in counts
        ):
            raise ValueError("event_counts 必须是非负整数数组的数组。")


def pooled_fleiss_kappa(event_counts: list[list[int]]) -> float | None:
    if not isinstance(event_counts, list):
        raise ValueError("event_counts 必须是数组。")
    if not event_counts:
        return None
    _validate_event_counts(event_counts)
    observed_values = []
    category_totals = None
    total_ratings = 0
    for counts in event_counts:
        total = sum(counts)
        if total < 2:
            continue
        observed_values.append(
            (sum(value * value for value in counts) - total) / (total * (total - 1))
        )
        if category_totals is None:
            category_totals = [0] * len(counts)
        elif len(category_totals) != len(counts):
            raise ValueError("event_counts 每个事件的类别数必须一致。")
        category_totals = [
            current + value for current, value in zip(category_totals, counts)
        ]
        total_ratings += total
    if not observed_values or category_totals is None or total_ratings == 0:
        return None
    observed = sum(observed_values) / len(observed_values)
    expected = sum((value / total_ratings) ** 2 for value in category_totals)
    if math.isclose(expected, 1.0, abs_tol=1e-15):
        return 1.0
    return (observed - expected) / (1 - expected)


def macro_fleiss_kappa(event_counts: list[list[int]]) -> float | None:
    if not isinstance(event_counts, list):
        raise ValueError("event_counts 必须是数组。")
    if not event_counts:
        return None
    _validate_event_counts(event_counts)
    values = [
        value
        for counts in event_counts
        if (value := fleiss_kappa_from_counts(counts)) is not None
    ]
    return sum(values) / len(values) if values else None


def rounded_interval(interval: dict[str, float] | None) -> dict[str, float] | None:
    if interval is None:
        return None
    return {"lower": round(interval["lower"], 6), "upper": round(interval["upper"], 6)}
