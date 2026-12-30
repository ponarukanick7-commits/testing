"""Sharpe, t-score with a multiple-testing bar, deflated Sharpe (Bailey & Lopez de Prado 2014)."""
import math
from statistics import NormalDist
import numpy as np

N01 = NormalDist()
EULER = 0.5772156649015329


def sharpe_daily(r):
    r = np.asarray(r, float)
    sd = r.std(ddof=1) if len(r) > 2 else 0
    return float(r.mean() / sd) if sd > 0 else 0.0


def t_score(r, lags=5):
    """Newey-West t of the mean, so overlapping holds don't inflate significance."""
    r = np.asarray(r, float)
    n, e = len(r), np.asarray(r) - np.mean(r)
    v = e @ e / n
    for k in range(1, min(lags, n - 1) + 1):
        v += 2 * (1 - k / (lags + 1)) * (e[k:] @ e[:-k]) / n
    return float(r.mean() / math.sqrt(v / n)) if v > 0 else 0.0


def luck_bar(n_trials):
    """3.0 (Harvey, Liu & Zhu 2016), or the 5% Bonferroni bar once that is higher."""
    return max(3.0, N01.inv_cdf(1 - 0.05 / (2 * max(1, n_trials))))


def deflated_sharpe(r, trial_sharpes, n_trials):
    """Probability the true Sharpe beats the best expected from n_trials lucky zero-edge ideas."""
    r = np.asarray(r, float)
    sr, n = sharpe_daily(r), len(r)
    if n < 30 or r.std() == 0:
        return 0.0
    z = (r - r.mean()) / r.std()
    skew, kurt = float((z ** 3).mean()), float((z ** 4).mean())
    sr0 = 0.0
    if n_trials > 1:
        # Never let a handful of similar trials pretend luck has less spread than pure noise.
        sd = max(float(np.std(trial_sharpes, ddof=1)) if len(trial_sharpes) > 1 else 0, 1 / math.sqrt(n))
        sr0 = sd * ((1 - EULER) * N01.inv_cdf(1 - 1 / n_trials) + EULER * N01.inv_cdf(1 - 1 / (n_trials * math.e)))
    den = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    return N01.cdf((sr - sr0) * math.sqrt(n - 1) / den)
