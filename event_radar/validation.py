from __future__ import annotations

import hashlib
import json
import math
import random
import statistics
from typing import Any, Iterable

from .models import iso, utcnow

STATUSES = {"registered", "running", "completed", "rejected", "promoted", "killed"}


def _id(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:20]


def register_experiment(
    *,
    family: str,
    name: str,
    hypothesis: str,
    strategy: str,
    params: dict | None = None,
    universe: str = "",
    timeframe: str = "",
    data_source: str = "",
    point_in_time: bool = False,
    costs_included: bool = False,
    train_window: str = "",
    test_window: str = "",
    kill_criteria: str = "",
    parent_id: str | None = None,
) -> dict[str, Any]:
    if not hypothesis.strip():
        raise ValueError("hypothesis is required before running a trial")
    if not kill_criteria.strip():
        raise ValueError("kill_criteria is required before running a trial")
    created = iso(utcnow())
    return {
        "id": _id(family, name, hypothesis, created),
        "family": family,
        "name": name,
        "hypothesis": hypothesis,
        "strategy": strategy,
        "params": params or {},
        "universe": universe,
        "timeframe": timeframe,
        "data_source": data_source,
        "point_in_time": point_in_time,
        "costs_included": costs_included,
        "train_window": train_window,
        "test_window": test_window,
        "kill_criteria": kill_criteria,
        "parent_id": parent_id,
        "status": "registered",
        "created_at": created,
    }


def _max_drawdown(series: list[float]) -> float:
    peak = 0.0
    equity = 0.0
    worst = 0.0
    for value in series:
        equity += value
        peak = max(peak, equity)
        worst = min(worst, equity - peak)
    return worst


def bootstrap_mean_ci(
    series: list[float], iterations: int = 2000, seed: int = 42
) -> tuple[float, float]:
    if not series:
        return (0.0, 0.0)
    rng = random.Random(seed)
    means = []
    n = len(series)
    for _ in range(iterations):
        means.append(sum(series[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    return (means[int(0.025 * iterations)], means[int(0.975 * iterations) - 1])


def metrics_from_r(series: Iterable[float], trial_count: int = 1) -> dict[str, Any]:
    values = [float(value) for value in series]
    n = len(values)
    if n == 0:
        raise ValueError("R series is empty")
    mean = statistics.fmean(values)
    stdev = statistics.stdev(values) if n > 1 else 0.0
    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    t_stat = mean / (stdev / math.sqrt(n)) if stdev > 0 else 0.0
    normal = statistics.NormalDist()
    # Two-sided normal approximation; deliberately simple and labeled as such.
    p_value = 2 * (1 - normal.cdf(abs(t_stat))) if n > 1 else 1.0
    trials = max(1, int(trial_count))
    bonferroni_p = min(1.0, p_value * trials)
    required_t = normal.inv_cdf(1 - 0.05 / (2 * trials)) if trials else 1.96
    ci_low, ci_high = bootstrap_mean_ci(values)
    return {
        "trades": n,
        "expectancy_r": round(mean, 6),
        "total_r": round(sum(values), 6),
        "stdev_r": round(stdev, 6),
        "sharpe_like_per_trade": round(mean / stdev, 6) if stdev else None,
        "t_stat": round(t_stat, 6),
        "p_value_normal_approx": round(p_value, 8),
        "trial_count": trials,
        "bonferroni_adjusted_p": round(bonferroni_p, 8),
        "required_t_for_family_alpha_0_05": round(required_t, 6),
        "passes_multiple_testing": bool(t_stat >= required_t and mean > 0),
        "bootstrap_mean_ci_95": [round(ci_low, 6), round(ci_high, 6)],
        "win_rate": round(len(wins) / n, 6),
        "avg_win_r": round(statistics.fmean(wins), 6) if wins else None,
        "avg_loss_r": round(statistics.fmean(losses), 6) if losses else None,
        "profit_factor": round(gross_win / gross_loss, 6) if gross_loss else None,
        "max_drawdown_r": round(_max_drawdown(values), 6),
        "best_r": max(values),
        "worst_r": min(values),
    }


def walk_forward_folds(
    series: list[float], folds: int = 4, train_fraction: float = 0.5
) -> list[dict[str, Any]]:
    """Expanding-train / next-block-test folds over an ordered R series."""
    if folds < 1:
        raise ValueError("folds must be >= 1")
    n = len(series)
    initial_train = max(1, int(n * train_fraction))
    remaining = n - initial_train
    if remaining < folds:
        raise ValueError("not enough observations for requested walk-forward folds")
    block = remaining // folds
    output = []
    for index in range(folds):
        train_end = initial_train + index * block
        test_end = n if index == folds - 1 else train_end + block
        train = series[:train_end]
        test = series[train_end:test_end]
        output.append(
            {
                "fold": index + 1,
                "train_n": len(train),
                "test_n": len(test),
                "train_expectancy_r": round(statistics.fmean(train), 6),
                "test_expectancy_r": round(statistics.fmean(test), 6),
                "test_total_r": round(sum(test), 6),
            }
        )
    return output


def perturbation_robustness(results: dict[str, float]) -> dict[str, Any]:
    """Summarize a parameter-grid expectancy map; a lone peak is fragile."""
    if not results:
        raise ValueError("perturbation results are empty")
    values = list(results.values())
    best_key = max(results, key=results.get)
    return {
        "grid_points": len(values),
        "positive_fraction": round(sum(value > 0 for value in values) / len(values), 6),
        "median_expectancy_r": round(statistics.median(values), 6),
        "best": {"params": best_key, "expectancy_r": results[best_key]},
        "worst_expectancy_r": min(values),
    }


def promotion_gates(
    experiment: dict,
    metrics: dict,
    *,
    oos_expectancy_r: float | None = None,
    robustness: dict | None = None,
    min_trades: int = 30,
    max_drawdown_r: float = -10.0,
) -> dict[str, Any]:
    blockers: list[str] = []
    if not experiment.get("point_in_time"):
        blockers.append("data is not declared point-in-time")
    if not experiment.get("costs_included"):
        blockers.append("fees/slippage/funding costs are not included")
    if metrics["trades"] < min_trades:
        blockers.append(f"only {metrics['trades']} trades (< {min_trades})")
    if metrics["expectancy_r"] <= 0:
        blockers.append("expectancy is not positive")
    if metrics["bootstrap_mean_ci_95"][0] <= 0:
        blockers.append("bootstrap 95% CI for mean R includes zero or below")
    if not metrics["passes_multiple_testing"]:
        blockers.append(
            "t-stat does not clear family-wise multiple-testing threshold "
            f"({metrics['t_stat']} < {metrics['required_t_for_family_alpha_0_05']}, "
            f"trials={metrics['trial_count']})"
        )
    if metrics["max_drawdown_r"] < max_drawdown_r:
        blockers.append(
            f"max drawdown {metrics['max_drawdown_r']}R exceeds limit {max_drawdown_r}R"
        )
    if oos_expectancy_r is None:
        blockers.append("no out-of-sample / walk-forward expectancy supplied")
    elif oos_expectancy_r <= 0:
        blockers.append("out-of-sample expectancy is not positive")
    if robustness is not None and robustness["positive_fraction"] < 0.6:
        blockers.append("parameter perturbation positive fraction below 60%")
    return {"promotable": not blockers, "blockers": blockers}


def make_run(
    experiment: dict,
    series: list[float],
    *,
    trial_count: int,
    oos_series: list[float] | None = None,
    perturbation: dict[str, float] | None = None,
    data_hash: str = "",
    notes: str = "",
) -> dict[str, Any]:
    metrics = metrics_from_r(series, trial_count=trial_count)
    folds = []
    oos_expectancy = None
    if oos_series:
        oos_expectancy = round(statistics.fmean(oos_series), 6)
    elif len(series) >= 20:
        folds = walk_forward_folds(series, folds=4)
        oos_expectancy = round(statistics.fmean([fold["test_expectancy_r"] for fold in folds]), 6)
    robustness = perturbation_robustness(perturbation) if perturbation else None
    gates = promotion_gates(
        experiment, metrics, oos_expectancy_r=oos_expectancy, robustness=robustness
    )
    run_at = iso(utcnow())
    return {
        "id": _id(experiment["id"], run_at, json.dumps(series)),
        "experiment_id": experiment["id"],
        "run_at": run_at,
        "r_series": series,
        "oos_r_series": oos_series or [],
        "metrics": metrics,
        "walk_forward_folds": folds,
        "oos_expectancy_r": oos_expectancy,
        "robustness": robustness,
        "gates": gates,
        "data_hash": data_hash
        or hashlib.sha256(json.dumps(series).encode()).hexdigest(),
        "notes": notes,
    }


def render_experiment(experiment: dict, runs: list[dict], trial_count: int) -> str:
    lines = [
        f"{experiment['id'][:10]} · {experiment['family']} / {experiment['name']} · "
        f"{experiment['status']} · family trials {trial_count}",
        f"Hypothesis: {experiment['hypothesis']}",
        f"Strategy: {experiment['strategy']} · params {json.dumps(experiment['params'])}",
        f"Universe/timeframe: {experiment['universe']} / {experiment['timeframe']}",
        f"Point-in-time: {experiment['point_in_time']} · costs included: "
        f"{experiment['costs_included']}",
        f"Kill criteria: {experiment['kill_criteria']}",
    ]
    if not runs:
        lines.append("Runs: none yet. Registering before running is the point.")
    for run in runs[:5]:
        metrics = run["metrics"]
        lines.append(
            f"Run {run['run_at']}: n={metrics['trades']} expectancy "
            f"{metrics['expectancy_r']}R total {metrics['total_r']}R win "
            f"{metrics['win_rate']:.1%} maxDD {metrics['max_drawdown_r']}R "
            f"t={metrics['t_stat']} required_t="
            f"{metrics['required_t_for_family_alpha_0_05']} "
            f"CI95={metrics['bootstrap_mean_ci_95']}"
        )
        if run["gates"]["promotable"]:
            lines.append("  Gates: PASS (still requires human promotion decision)")
        else:
            lines.append("  Gates blocked: " + "; ".join(run["gates"]["blockers"]))
    return "\n".join(lines)
