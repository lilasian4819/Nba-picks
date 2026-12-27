"""The ensemble: three simple models that vote on each game."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .features import FEATURES, TOTAL_FEATURES

SKIP_SEASONS = 1       # the first season only warms up the ratings
YEAR_DECAY = 0.88      # older seasons count a little less


def _trees():
    return HistGradientBoostingRegressor(learning_rate=0.035, max_iter=160, max_leaf_nodes=7,
                                         min_samples_leaf=120, l2_regularization=20, random_state=0)


def _logit():
    try:                                        # scikit-learn 1.10 swapped C for alpha = 1 / C
        return LogisticRegression(alpha=20.0)
    except TypeError:
        return LogisticRegression(C=0.05)


class Ensemble:
    def fit(self, df: pd.DataFrame) -> "Ensemble":
        df = df[df.season >= df.season.min() + SKIP_SEASONS]
        w = (YEAR_DECAY ** (df.season.max() - df.season)).to_numpy()
        X, T = df[FEATURES].astype(float), df[TOTAL_FEATURES].astype(float)
        self.ridge = make_pipeline(StandardScaler(), Ridge(30.0)).fit(X, df.margin, ridge__sample_weight=w)
        self.trees = _trees().fit(X, df.margin, sample_weight=w)
        self.logit = make_pipeline(StandardScaler(), _logit()).fit(
            X, df.margin > 0, logisticregression__sample_weight=w)
        self.t_ridge = make_pipeline(StandardScaler(), Ridge(30.0)).fit(T, df.total, ridge__sample_weight=w)
        self.t_trees = _trees().fit(T, df.total, sample_weight=w)
        # Typical miss, from the newest seasons. Fitted misses run slightly small, hence the 2%.
        new = df.season >= df.season.max() - 2
        m, t = self._margin(X[new]), self._total(T[new])
        self.sd_margin = 1.02 * float(np.std(df.margin[new] - m))
        self.sd_total = 1.02 * float(np.std(df.total[new] - t))
        return self

    def _margin(self, X):
        return 0.6 * self.ridge.predict(X) + 0.4 * self.trees.predict(X)

    def _total(self, T):
        return 0.6 * self.t_ridge.predict(T) + 0.4 * self.t_trees.predict(T)

    def predict(self, df: pd.DataFrame) -> pd.DataFrame:
        X, T = df[FEATURES].astype(float), df[TOTAL_FEATURES].astype(float)
        margin, total = self._margin(X), self._total(T)
        from_margin = norm.cdf(margin / self.sd_margin)
        p = 0.5 * from_margin + 0.5 * self.logit.predict_proba(X)[:, 1]
        z = 1.2816                                            # middle 80% of a bell curve
        return pd.DataFrame({
            "p_home": p, "margin": margin, "total": total,
            "pts_home": (total + margin) / 2, "pts_away": (total - margin) / 2,
            "total_lo": total - z * self.sd_total, "total_hi": total + z * self.sd_total,
        }, index=df.index)


def score(pred: pd.DataFrame, df: pd.DataFrame) -> dict:
    win = (df.margin > 0).to_numpy()
    p = pred.p_home.clip(0.01, 0.99).to_numpy()
    return {
        "games": len(df),
        "accuracy": float(((p > 0.5) == win).mean()),
        "brier": float(((p - win) ** 2).mean()),
        "log_loss": float(-(win * np.log(p) + (1 - win) * np.log(1 - p)).mean()),
        "margin_miss": float((pred.margin - df.margin).abs().mean()),
        "total_miss": float((pred.total - df.total).abs().mean()),
        "team_miss": float(((pred.pts_home - df.pts_h).abs() + (pred.pts_away - df.pts_a).abs()).mean() / 2),
        "in_80_range": float(df.total.between(pred.total_lo, pred.total_hi).mean()),
    }


def backtest(known: pd.DataFrame, assumed: pd.DataFrame, seasons, spread: pd.Series) -> tuple[pd.DataFrame, pd.DataFrame]:
    """For each season, train only on earlier seasons, then predict it."""
    rows, preds = [], []
    for s in seasons:
        train, k, a = known[known.season < s], known[known.season == s], assumed[assumed.season == s]
        if k.empty:
            continue
        m = Ensemble().fit(train)
        pk, pa = m.predict(k), m.predict(a)
        rows.append({"season": s, "lineups": "actual", **score(pk, k)})
        rows.append({"season": s, "lineups": "last game's", **score(pa, a)})
        rows.append({"season": s, "lineups": "always pick home", "games": len(k),
                     "accuracy": float((k.margin > 0).mean())})
        line = spread[k.index]
        real = line.notna() & (line != 0)                     # yardstick: did the bookmakers' favourite win?
        rows.append({"season": s, "lineups": "bookmakers' favourite", "games": int(real.sum()),
                     "accuracy": float(((line > 0) == (k.margin > 0))[real].mean()),
                     "margin_miss": float((line - k.margin)[real].abs().mean())})
        preds.append(pd.concat([k[["game_id", "season", "game_date", "home", "away", "margin", "total"]],
                                pk.add_prefix("known_"), pa.add_prefix("assumed_")], axis=1))
    return pd.DataFrame(rows), pd.concat(preds)
