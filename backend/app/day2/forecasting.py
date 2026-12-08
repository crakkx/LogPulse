"""Lightweight time-series forecasting with backtested model selection.

Models: naive (last value), EWMA (level only) and Holt's linear trend. Each metric series is
backtested with rolling-origin one-step-ahead forecasts on its most recent 30% of points, and
the model with the lowest MAE is used. Forecasts carry an uncertainty band from backtest RMSE.
Only data up to the prediction cutoff is ever used.
"""
import math
from typing import Dict, List, Optional, Sequence, Tuple

MIN_POINTS = 8


def naive_forecast(y: Sequence[float], steps: int) -> List[float]:
    return [float(y[-1])] * steps


def ewma_forecast(y: Sequence[float], steps: int, alpha: float = 0.3) -> List[float]:
    level = float(y[0])
    for v in y[1:]:
        level = alpha * float(v) + (1 - alpha) * level
    return [level] * steps


def holt_forecast(y: Sequence[float], steps: int, alpha: float = 0.5, beta: float = 0.3) -> List[float]:
    if len(y) < 2:
        return naive_forecast(y, steps)
    level, trend = float(y[0]), float(y[1]) - float(y[0])
    for v in y[1:]:
        prev_level = level
        level = alpha * float(v) + (1 - alpha) * (level + trend)
        trend = beta * (level - prev_level) + (1 - beta) * trend
    return [level + (h + 1) * trend for h in range(steps)]


MODELS = {"naive": naive_forecast, "ewma": ewma_forecast, "holt_linear": holt_forecast}


def backtest(y: Sequence[float]) -> Dict[str, Dict[str, float]]:
    """Rolling-origin one-step-ahead backtest on the last 30% of the series (at least 3 points)."""
    n = len(y)
    start = max(4, int(n * 0.7))
    if n - start < 3:
        start = max(4, n - 3)
    out: Dict[str, Dict[str, float]] = {}
    for name, fn in MODELS.items():
        errs = []
        for t in range(start, n):
            pred = fn(y[:t], 1)[0]
            errs.append(float(y[t]) - pred)
        if errs:
            mae = sum(abs(e) for e in errs) / len(errs)
            rmse = math.sqrt(sum(e * e for e in errs) / len(errs))
            out[name] = {"mae": round(mae, 6), "rmse": round(rmse, 6), "n_backtest": len(errs)}
    return out


def select_and_forecast(
    y: Sequence[float], steps: int
) -> Tuple[Optional[str], Dict[str, Dict[str, float]], List[float], float]:
    """Return (model, backtest table, forecast, rmse). model is None if the history is too short."""
    if len(y) < MIN_POINTS:
        return None, {}, [], 0.0
    table = backtest(y)
    if not table:
        return None, {}, [], 0.0
    best = min(table, key=lambda k: (table[k]["mae"], k != "naive"))  # ties go to the simplest model
    return best, table, MODELS[best](y, steps), table[best]["rmse"]
