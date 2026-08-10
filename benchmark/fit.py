"""Fit the ranking weights to the recorded features, and say what wins.

Two metrics, because one of them is unfair on its own:

    volume  — share of all lines changed after the cutoff that landed in the top N.
              Structurally favours large files: a 3,000-line module accumulates
              more edited lines than a 50-line one whatever its importance.
    rate    — the same, but each file's future edits divided by its size. This
              asks "where does change concentrate per line", which no longer
              rewards a method for simply picking the biggest things.

A weighting that only wins on `volume` has won the argument it was handed.
"""

from __future__ import annotations

import itertools
import json
import math
import statistics as stats
import sys
from pathlib import Path

TOP_N = 20


def _normalise(values: list[float]) -> list[float]:
    lo, hi = min(values), max(values)
    if math.isclose(lo, hi):
        return [0.0] * len(values)
    return [(v - lo) / (hi - lo) for v in values]


def _terms(files: list[dict]) -> dict[str, list[float]]:
    return {
        "pagerank": [f["pagerank"] for f in files],
        "churn": [f["churn"] for f in files],
        "fan_in": _normalise([float(f["fan_in"]) for f in files]),
        "loc": _normalise([math.log1p(f["loc"]) for f in files]),
    }


def _shares(files: list[dict], picked: list[int]) -> tuple[float, float]:
    volume_total = sum(f["future_lines"] for f in files)
    rate_total = sum(f["future_lines"] / max(f["loc"], 1) for f in files)
    if volume_total <= 0 or rate_total <= 0:
        return 0.0, 0.0
    volume = sum(files[i]["future_lines"] for i in picked) / volume_total
    rate = sum(files[i]["future_lines"] / max(files[i]["loc"], 1) for i in picked) / rate_total
    return volume, rate


def _top(values: list[float]) -> list[int]:
    return sorted(range(len(values)), key=lambda i: -values[i])[:TOP_N]


def evaluate(repos: list[dict], weights: dict[str, float]) -> tuple[float, float]:
    volumes, rates = [], []
    for repo in repos:
        files = repo["files"]
        terms = _terms(files)
        scored = [sum(weights[k] * terms[k][i] for k in weights) for i in range(len(files))]
        volume, rate = _shares(files, _top(scored))
        volumes.append(volume)
        rates.append(rate)
    return stats.mean(volumes), stats.mean(rates)


def main() -> None:
    repos = json.loads(Path(sys.argv[1]).read_text())
    print(f"{len(repos)} repositories, top {TOP_N}\n")

    named = {
        "shipped 0.3.0": {"pagerank": 0.45, "churn": 0.30, "fan_in": 0.15, "loc": 0.10},
        "churn only": {"pagerank": 0.0, "churn": 1.0, "fan_in": 0.0, "loc": 0.0},
        "size only": {"pagerank": 0.0, "churn": 0.0, "fan_in": 0.0, "loc": 1.0},
        "fan-in only": {"pagerank": 0.0, "churn": 0.0, "fan_in": 1.0, "loc": 0.0},
        "pagerank only": {"pagerank": 1.0, "churn": 0.0, "fan_in": 0.0, "loc": 0.0},
        "graph only": {"pagerank": 0.75, "churn": 0.0, "fan_in": 0.25, "loc": 0.0},
    }
    print(f"{'weighting':18} {'volume':>8} {'rate':>8}")
    for name, w in named.items():
        volume, rate = evaluate(repos, w)
        print(f"{name:18} {volume:7.1%} {rate:7.1%}")

    steps = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
    best: dict[str, tuple[float, dict[str, float]]] = {}
    for pr, ch, fi in itertools.product(steps, repeat=3):
        if pr + ch + fi > 1.0 + 1e-9:
            continue
        weights = {
            "pagerank": pr,
            "churn": ch,
            "fan_in": fi,
            "loc": round(1.0 - pr - ch - fi, 4),
        }
        volume, rate = evaluate(repos, weights)
        for metric, value in (("volume", volume), ("rate", rate)):
            if metric not in best or value > best[metric][0]:
                best[metric] = (value, weights)

    print("\nbest weighting found by grid search")
    for metric, (value, weights) in best.items():
        terms = ", ".join(f"{k} {v:g}" for k, v in weights.items())
        print(f"  by {metric:6} {value:6.1%}   {terms}")


if __name__ == "__main__":
    main()
