"""Purged chronological walk-forward CV with embargo, inner-CV tuning, honest metrics & n+1 forecast."""

from __future__ import annotations

import inspect
import warnings
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
    RandomForestClassifier,
    RandomForestRegressor,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import ElasticNet, LogisticRegression, Ridge
from sklearn.metrics import balanced_accuracy_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import RobustScaler

from src.features import ALL_FEATURE_COLS, TECHNICAL_FEATURE_COLS

_LOGREG_USES_ALPHA = "alpha" in inspect.signature(LogisticRegression.__init__).parameters

MIN_HORIZON = 1
MAX_HORIZON = 20


def validate_horizon(horizon: int) -> int:
    """Validate requested forecast horizon strictly within [1, 20] bars/days."""
    try:
        h = int(horizon)
    except Exception as exc:
        raise ValueError(f"Horizon must be an integer between {MIN_HORIZON} and {MAX_HORIZON}.") from exc
    if h < MIN_HORIZON or h > MAX_HORIZON:
        raise ValueError(f"Horizon={h} is out of supported range [{MIN_HORIZON}, {MAX_HORIZON}].")
    return h


def _horizon_return_clip(horizon: int, *, base: float = 0.25, ceiling: float = 0.65) -> float:
    """Scale return clipping gently with horizon so multi-day moves aren't artificially capped."""
    h = max(1, int(horizon))
    return min(ceiling, base + 0.02 * (h - 1))


def _make_logreg(c_val: float) -> LogisticRegression:
    """Instantiate LogisticRegression cleanly across sklearn <1.10 (C) and >=1.10 (alpha=1/C)."""
    if _LOGREG_USES_ALPHA:
        return LogisticRegression(alpha=1.0 / max(c_val, 1e-6), max_iter=1000, random_state=42)
    return LogisticRegression(C=c_val, max_iter=1000, random_state=42)


def purged_walk_forward_splits(
    n_samples: int,
    *,
    n_splits: int = 5,
    horizon: int = 1,
    embargo: Optional[int] = None,
    min_train_size: Optional[int] = None,
    rolling_window: Optional[int] = None,
) -> List[Tuple[np.ndarray, np.ndarray]]:
    """Generate strictly chronological walk-forward folds with purge + embargo.

    Guarantees ZERO target-window overlap:
      If a training row `i` predicts `i + horizon`, then `i + horizon < test_start`
      must hold, PLUS an additional embargo buffer: `max(train_idx) <= test_start - purge - embargo - 1`.
    """
    purge = max(1, int(horizon))
    emb = max(2, int(horizon)) if embargo is None else max(0, int(embargo))
    gap = purge + emb

    if min_train_size is None:
        min_train_size = max(40, int(n_samples * 0.45))

    remaining = n_samples - min_train_size - gap
    if remaining < n_splits * 5:
        n_splits = max(2, remaining // 8)
    if remaining < 10 or n_splits < 2:
        raise ValueError(
            f"Not enough samples ({n_samples}) for purged walk-forward CV (gap={gap}, min_train={min_train_size})"
        )

    test_size = remaining // n_splits
    splits: List[Tuple[np.ndarray, np.ndarray]] = []
    for k in range(n_splits):
        test_start = min_train_size + gap + k * test_size
        test_end = test_start + test_size if k < n_splits - 1 else n_samples
        train_end = test_start - gap  # exclusive upper bound -> max(train_idx) = test_start - gap - 1
        train_start = max(0, train_end - rolling_window) if rolling_window else 0
        if train_end - train_start < 20 or test_end - test_start < 3:
            continue
        splits.append((np.arange(train_start, train_end), np.arange(test_start, test_end)))
    return splits


def _inner_purged_splits(n_train: int, *, horizon: int = 1, n_splits: int = 3) -> List[Tuple[np.ndarray, np.ndarray]]:
    h = max(1, int(horizon))
    gap = h + max(1, min(3, h // 4 + 1))
    min_tr = max(20, int(n_train * 0.45))
    rem = n_train - min_tr - gap
    if rem < n_splits * 4:
        return []
    ts = rem // n_splits
    out = []
    for k in range(n_splits):
        t0 = min_tr + gap + k * ts
        t1 = t0 + ts if k < n_splits - 1 else n_train
        tr_end = t0 - gap
        if tr_end >= 15 and t1 - t0 >= 3:
            out.append((np.arange(0, tr_end), np.arange(t0, t1)))
    return out


def _tune_ridge_alpha(X_tr: np.ndarray, y_tr: np.ndarray, *, horizon: int) -> float:
    alphas = [1.0, 10.0, 50.0, 200.0, 800.0]
    inner = _inner_purged_splits(len(X_tr), horizon=horizon)
    if not inner:
        return 50.0
    best_alpha, best_mse = 50.0, float("inf")
    for a in alphas:
        errs = []
        for itr, iva in inner:
            pipe = Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", RobustScaler()), ("m", Ridge(alpha=a))])
            pipe.fit(X_tr[itr], y_tr[itr])
            pred = pipe.predict(X_tr[iva])
            errs.append(float(np.mean((pred - y_tr[iva]) ** 2)))
        score = float(np.mean(errs))
        if score < best_mse:
            best_mse = score
            best_alpha = a
    return best_alpha


def _tune_elasticnet(X_tr: np.ndarray, y_tr: np.ndarray, *, horizon: int) -> Tuple[float, float]:
    grid = [(0.0005, 0.2), (0.001, 0.3), (0.005, 0.3), (0.01, 0.5), (0.03, 0.5)]
    inner = _inner_purged_splits(len(X_tr), horizon=horizon)
    if not inner:
        return 0.005, 0.3
    best, best_mse = (0.005, 0.3), float("inf")
    for alpha, l1_ratio in grid:
        errs = []
        for itr, iva in inner:
            pipe = Pipeline(
                [
                    ("imp", SimpleImputer(strategy="median")),
                    ("sc", RobustScaler()),
                    ("m", ElasticNet(alpha=alpha, l1_ratio=l1_ratio, max_iter=3000, random_state=42)),
                ]
            )
            pipe.fit(X_tr[itr], y_tr[itr])
            pred = pipe.predict(X_tr[iva])
            errs.append(float(np.mean((pred - y_tr[iva]) ** 2)))
        score = float(np.mean(errs))
        if score < best_mse:
            best_mse = score
            best = (alpha, l1_ratio)
    return best


def _tune_logreg_c(X_tr: np.ndarray, y_tr: np.ndarray, *, horizon: int) -> float:
    cs = [0.02, 0.1, 0.5, 1.0]
    inner = _inner_purged_splits(len(X_tr), horizon=horizon)
    if not inner:
        return 0.1
    best_c, best_ll = 0.1, float("inf")
    for c in cs:
        lls = []
        for itr, iva in inner:
            if len(np.unique(y_tr[itr])) < 2:
                continue
            pipe = Pipeline(
                [
                    ("imp", SimpleImputer(strategy="median")),
                    ("sc", RobustScaler()),
                    ("m", _make_logreg(c)),
                ]
            )
            pipe.fit(X_tr[itr], y_tr[itr])
            p = np.clip(pipe.predict_proba(X_tr[iva])[:, 1], 1e-5, 1 - 1e-5)
            lls.append(float(log_loss(y_tr[iva], p, labels=[0, 1])))
        if lls:
            score = float(np.mean(lls))
            if score < best_ll:
                best_ll = score
                best_c = c
    return best_c


def _safe_spearman(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    if len(y_true) < 5 or np.std(y_pred) < 1e-12 or np.std(y_true) < 1e-12:
        return 0.0
    corr = spearmanr(y_true, y_pred).statistic
    return 0.0 if np.isnan(corr) else round(float(corr), 4)


def _calibration_summary(y_true: np.ndarray, probs: np.ndarray) -> Dict[str, float]:
    probs_c = np.clip(probs, 1e-6, 1 - 1e-6)
    gap = float(np.mean(probs_c) - np.mean(y_true))
    # 3 quantile-ish reliability buckets for compact auditability
    buckets = []
    for lo, hi in ((0.0, 0.4), (0.4, 0.6), (0.6, 1.01)):
        m = (probs_c >= lo) & (probs_c < hi)
        if m.sum() >= 3:
            buckets.append(
                {
                    "range": f"{lo:.1f}-{min(hi, 1.0):.1f}",
                    "n": int(m.sum()),
                    "pred_mean": round(float(probs_c[m].mean()), 3),
                    "obs_rate": round(float(y_true[m].mean()), 3),
                }
            )
    return {
        "mean_pred_prob": round(float(probs_c.mean()), 4),
        "observed_pos_rate": round(float(y_true.mean()), 4),
        "calibration_gap": round(gap, 4),
        "buckets": buckets,
    }


def _eval_regression(
    name: str,
    y_ret: np.ndarray,
    pred_ret: np.ndarray,
    curr_close: np.ndarray,
    naive_price_rmse: float,
    *,
    target_kind: str = "raw_return",
    horizon: int = 1,
) -> Dict:
    clip_lim = _horizon_return_clip(horizon, base=0.35, ceiling=0.75)
    pred_ret_c = np.clip(pred_ret, -clip_lim, clip_lim)
    actual_close = curr_close * (1.0 + y_ret)
    pred_close = curr_close * (1.0 + pred_ret_c)

    price_rmse = float(np.sqrt(np.mean((pred_close - actual_close) ** 2)))
    price_mae = float(np.mean(np.abs(pred_close - actual_close)))
    mean_close = max(float(np.mean(actual_close)), 1e-9)
    price_rmse_pct = (price_rmse / mean_close) * 100.0
    mape_pct = float(np.mean(np.abs(pred_close - actual_close) / np.maximum(np.abs(actual_close), 1e-9)) * 100.0)
    delta_rmse_vs_naive = (
        ((price_rmse - naive_price_rmse) / naive_price_rmse) * 100.0 if naive_price_rmse > 0 else 0.0
    )
    ret_rmse_bps = float(np.sqrt(np.mean((pred_ret_c - y_ret) ** 2)) * 10000.0)

    return {
        "model": name,
        "target_kind": target_kind,
        "n_oos": int(len(y_ret)),
        "price_rmse": round(price_rmse, 4),
        "price_rmse_pct": round(price_rmse_pct, 4),
        "delta_rmse_vs_naive_pct": round(delta_rmse_vs_naive, 3),
        "mae_native": round(price_mae, 4),
        "ret_rmse_bps": round(ret_rmse_bps, 2),
        # Explicitly marked as scale sanity only — NOT directional edge!
        "scale_sanity_1_minus_mape_pct": round(max(0.0, 100.0 - mape_pct), 3),
        "spearman_ic": _safe_spearman(y_ret, pred_ret_c),
    }


def _eval_classification(name: str, y_dir: np.ndarray, probs: np.ndarray, *, target_kind: str = "raw_dir") -> Dict:
    p = np.clip(probs, 1e-5, 1.0 - 1e-5)
    preds = (p >= 0.5).astype(int)
    auc = round(float(roc_auc_score(y_dir, p)), 4) if len(np.unique(y_dir)) == 2 else 0.5
    bal_acc = round(float(balanced_accuracy_score(y_dir, preds)), 4)
    brier = round(float(brier_score_loss(y_dir, p)), 4)
    ll = round(float(log_loss(y_dir, p, labels=[0, 1])), 4)
    return {
        "model": name,
        "target_kind": target_kind,
        "n_oos": int(len(y_dir)),
        "roc_auc": auc,
        "balanced_accuracy": bal_acc,
        "brier": brier,
        "log_loss": ll,
        "calibration": _calibration_summary(y_dir, p),
    }


def run_walk_forward_modeling(
    feat_df: pd.DataFrame,
    *,
    ticker: str,
    horizon: int = 1,
    n_splits: int = 5,
) -> Dict:
    """Train & evaluate all regression + classification families with strict purged walk-forward CV."""
    horizon = validate_horizon(horizon)
    if feat_df is None or feat_df.empty or "current_close" not in feat_df.columns:
        return {
            "ticker": ticker,
            "horizon": horizon,
            "status": "insufficient_history",
            "status_message": f"No usable feature rows for +{horizon}-bar horizon (short or empty price history).",
            "n_trainable": 0,
            "n_oos": 0,
            "sent_coverage_pct": 0.0,
            "fold_bounds": [],
            "regression_metrics": [],
            "classification_metrics": [],
            "oos_predictions": pd.DataFrame(),
            "next_forecast": {
                "horizon": horizon,
                "last_bar_utc": "",
                "last_close": 0.0,
                "pred_close": 0.0,
                "pred_ret_pct": 0.0,
                "oos_rmse_band": 0.0,
                "band_low": 0.0,
                "band_high": 0.0,
                "prob_up": 0.5,
                "best_reg_model": "naive_persistence",
                "best_clf_model": "majority_class",
                "oos_price_rmse_pct": 0.0,
                "oos_delta_rmse_vs_naive_pct": 0.0,
                "oos_mae_native": 0.0,
                "oos_scale_sanity_1_minus_mape_pct": 0.0,
                "oos_spearman_ic": 0.0,
                "oos_roc_auc": 0.5,
                "oos_balanced_acc": 0.5,
                "oos_brier": 0.25,
                "oos_log_loss": 0.6931,
                "oos_calib_gap": 0.0,
                "majority_brier": 0.25,
                "majority_log_loss": 0.6931,
                "excess_delta_rmse_pct": 0.0,
                "excess_roc_auc": 0.5,
                "excess_spearman_ic": 0.0,
                "bench_available": False,
            },
        }

    trainable = feat_df.dropna(subset=["target_ret", "target_dir"]).copy()
    # Wait for initial rolling technical warm-up only when history comfortably supports horizon
    if len(trainable) > 85 + horizon:
        trainable = trainable.iloc[25:].copy()

    sent_coverage_pct = (
        round(float(feat_df["has_sent"].mean() * 100.0), 2) if "has_sent" in feat_df.columns and len(feat_df) else 0.0
    )
    purge_gap = max(1, horizon) + max(2, horizon)

    def _insufficient_result(status: str, msg: str) -> Dict:
        last_close_fb = float(feat_df["current_close"].iloc[-1])
        return {
            "ticker": ticker,
            "horizon": horizon,
            "status": status,
            "status_message": msg,
            "n_trainable": int(len(trainable)),
            "n_oos": 0,
            "sent_coverage_pct": sent_coverage_pct,
            "fold_bounds": [],
            "regression_metrics": [],
            "classification_metrics": [],
            "oos_predictions": pd.DataFrame(),
            "next_forecast": {
                "horizon": horizon,
                "last_bar_utc": str(feat_df.index[-1]),
                "last_close": round(last_close_fb, 4),
                "pred_close": round(last_close_fb, 4),
                "pred_ret_pct": 0.0,
                "oos_rmse_band": 0.0,
                "band_low": round(last_close_fb, 4),
                "band_high": round(last_close_fb, 4),
                "prob_up": 0.5,
                "best_reg_model": "naive_persistence",
                "best_clf_model": "majority_class",
                "oos_price_rmse_pct": 0.0,
                "oos_delta_rmse_vs_naive_pct": 0.0,
                "oos_mae_native": 0.0,
                "oos_scale_sanity_1_minus_mape_pct": 0.0,
                "oos_spearman_ic": 0.0,
                "oos_roc_auc": 0.5,
                "oos_balanced_acc": 0.5,
                "oos_brier": 0.25,
                "oos_log_loss": 0.6931,
                "oos_calib_gap": 0.0,
                "majority_brier": 0.25,
                "majority_log_loss": 0.6931,
                "excess_delta_rmse_pct": 0.0,
                "excess_roc_auc": 0.5,
                "excess_spearman_ic": 0.0,
                "bench_available": bool(feat_df["bench_available"].max() == 1) if "bench_available" in feat_df.columns else False,
            },
        }

    if len(trainable) < 55:
        return _insufficient_result(
            "insufficient_history",
            f"Only {len(trainable)} trainable bar(s) available (minimum 55 needed for purged walk-forward CV).",
        )

    X_all = trainable[ALL_FEATURE_COLS].to_numpy(dtype=float)
    X_price = trainable[TECHNICAL_FEATURE_COLS].to_numpy(dtype=float)
    y_ret = trainable["target_ret"].to_numpy(dtype=float)
    bench_ok = bool(trainable["bench_available"].max() == 1) if "bench_available" in trainable.columns else trainable["target_excess_ret"].notna().any()
    if bench_ok:
        trainable["target_excess_ret"] = trainable["target_excess_ret"].fillna(0.0)
        trainable["target_excess_dir"] = trainable["target_excess_dir"].fillna(0.0)
    y_exc = trainable["target_excess_ret"].to_numpy(dtype=float) if bench_ok else np.zeros(len(trainable))
    y_dir = trainable["target_dir"].to_numpy(dtype=int)
    y_exc_dir = trainable["target_excess_dir"].to_numpy(dtype=int) if bench_ok else np.zeros(len(trainable), dtype=int)
    curr_close = trainable["current_close"].to_numpy(dtype=float)
    bar_dates = trainable.index

    try:
        splits = purged_walk_forward_splits(len(trainable), n_splits=n_splits, horizon=horizon)
    except ValueError as exc:
        return _insufficient_result(
            "insufficient_history_for_horizon",
            f"Horizon +{horizon} requires longer history for zero-leakage purged CV (gap={purge_gap} bars): {exc}. Horizon was NOT clamped.",
        )
    if len(splits) < 2:
        return _insufficient_result(
            "insufficient_history_for_horizon",
            f"Only {len(splits)} valid purged CV fold(s) available for +{horizon} horizon (n_trainable={len(trainable)}, gap={purge_gap}). Try a shorter horizon or longer history; horizon was NOT clamped.",
        )

    reg_preds: Dict[str, List[float]] = {
        "naive_persistence": [],
        "Ridge": [],
        "Ridge_price_only": [],
        "ElasticNet": [],
        "HistGBM": [],
        "RandomForest": [],
    }
    exc_preds: Dict[str, List[float]] = {"naive_excess": [], "Ridge_excess": []}
    clf_probs: Dict[str, List[float]] = {
        "majority_class": [],
        "LogisticRegression": [],
        "HistGBM_clf": [],
        "RandomForest_clf": [],
    }
    exc_clf_probs: Dict[str, List[float]] = {"majority_excess": [], "Logistic_excess": []}

    oos_y_ret: List[float] = []
    oos_y_exc: List[float] = []
    oos_y_dir: List[int] = []
    oos_y_exc_dir: List[int] = []
    oos_close: List[float] = []
    oos_dates: List[pd.Timestamp] = []
    oos_fold_ids: List[int] = []
    fold_bounds: List[Dict] = []

    for fold_i, (tr, te) in enumerate(splits):
        fold_bounds.append(
            {
                "fold": fold_i + 1,
                "train_start": str(bar_dates[tr[0]]),
                "train_end": str(bar_dates[tr[-1]]),
                "test_start": str(bar_dates[te[0]]),
                "test_end": str(bar_dates[te[-1]]),
                "gap_bars": int(te[0] - tr[-1] - 1),
                "n_train": int(len(tr)),
                "n_test": int(len(te)),
            }
        )

        Xtr, Xte = X_all[tr], X_all[te]
        Xtr_p, Xte_p = X_price[tr], X_price[te]
        ytr_r, yte_r = y_ret[tr], y_ret[te]
        ytr_e, yte_e = y_exc[tr], y_exc[te]
        ytr_d, yte_d = y_dir[tr], y_dir[te]
        ytr_ed, yte_ed = y_exc_dir[tr], y_exc_dir[te]

        # Inner chronological CV tuning (strictly inside tr!)
        alpha_ridge = _tune_ridge_alpha(Xtr, ytr_r, horizon=horizon)
        alpha_ridge_p = _tune_ridge_alpha(Xtr_p, ytr_r, horizon=horizon)
        en_alpha, en_l1 = _tune_elasticnet(Xtr, ytr_r, horizon=horizon)
        alpha_exc = _tune_ridge_alpha(Xtr, ytr_e, horizon=horizon)
        c_log = _tune_logreg_c(Xtr, ytr_d, horizon=horizon)
        c_log_exc = _tune_logreg_c(Xtr, ytr_ed, horizon=horizon)

        # Baselines
        reg_preds["naive_persistence"].extend(np.zeros(len(te)).tolist())
        exc_preds["naive_excess"].extend(np.zeros(len(te)).tolist())
        base_rate = float(np.mean(ytr_d))
        clf_probs["majority_class"].extend(np.full(len(te), base_rate).tolist())
        base_rate_exc = float(np.mean(ytr_ed))
        exc_clf_probs["majority_excess"].extend(np.full(len(te), base_rate_exc).tolist())

        # Regressors
        m_ridge = Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", RobustScaler()), ("m", Ridge(alpha=alpha_ridge))])
        m_ridge.fit(Xtr, ytr_r)
        reg_preds["Ridge"].extend(m_ridge.predict(Xte).tolist())

        m_ridge_p = Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", RobustScaler()), ("m", Ridge(alpha=alpha_ridge_p))])
        m_ridge_p.fit(Xtr_p, ytr_r)
        reg_preds["Ridge_price_only"].extend(m_ridge_p.predict(Xte_p).tolist())

        m_en = Pipeline(
            [
                ("imp", SimpleImputer(strategy="median")),
                ("sc", RobustScaler()),
                ("m", ElasticNet(alpha=en_alpha, l1_ratio=en_l1, max_iter=3000, random_state=42)),
            ]
        )
        m_en.fit(Xtr, ytr_r)
        reg_preds["ElasticNet"].extend(m_en.predict(Xte).tolist())

        m_hgb = Pipeline(
            [
                ("imp", SimpleImputer(strategy="median")),
                ("m", HistGradientBoostingRegressor(max_depth=3, min_samples_leaf=20, l2_regularization=1.0, learning_rate=0.05, max_iter=80, random_state=42)),
            ]
        )
        m_hgb.fit(Xtr, ytr_r)
        reg_preds["HistGBM"].extend(m_hgb.predict(Xte).tolist())

        m_rf = Pipeline(
            [
                ("imp", SimpleImputer(strategy="median")),
                ("m", RandomForestRegressor(max_depth=4, min_samples_leaf=15, n_estimators=120, random_state=42, n_jobs=1)),
            ]
        )
        m_rf.fit(Xtr, ytr_r)
        reg_preds["RandomForest"].extend(m_rf.predict(Xte).tolist())

        # Market-neutral excess return regressor
        m_exc = Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", RobustScaler()), ("m", Ridge(alpha=alpha_exc))])
        m_exc.fit(Xtr, ytr_e)
        exc_preds["Ridge_excess"].extend(m_exc.predict(Xte).tolist())

        # Classifiers
        if len(np.unique(ytr_d)) == 2:
            mc_log = Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", RobustScaler()), ("m", _make_logreg(c_log))])
            mc_log.fit(Xtr, ytr_d)
            clf_probs["LogisticRegression"].extend(mc_log.predict_proba(Xte)[:, 1].tolist())

            mc_hgb = Pipeline(
                [
                    ("imp", SimpleImputer(strategy="median")),
                    ("m", HistGradientBoostingClassifier(max_depth=3, min_samples_leaf=20, l2_regularization=1.0, learning_rate=0.05, max_iter=80, random_state=42)),
                ]
            )
            mc_hgb.fit(Xtr, ytr_d)
            clf_probs["HistGBM_clf"].extend(mc_hgb.predict_proba(Xte)[:, 1].tolist())

            mc_rf = Pipeline(
                [
                    ("imp", SimpleImputer(strategy="median")),
                    ("m", RandomForestClassifier(max_depth=4, min_samples_leaf=15, n_estimators=120, random_state=42, n_jobs=1)),
                ]
            )
            mc_rf.fit(Xtr, ytr_d)
            clf_probs["RandomForest_clf"].extend(mc_rf.predict_proba(Xte)[:, 1].tolist())
        else:
            for nm in ("LogisticRegression", "HistGBM_clf", "RandomForest_clf"):
                clf_probs[nm].extend(np.full(len(te), base_rate).tolist())

        if bench_ok and len(np.unique(ytr_ed)) == 2:
            mc_elog = Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", RobustScaler()), ("m", _make_logreg(c_log_exc))])
            mc_elog.fit(Xtr, ytr_ed)
            exc_clf_probs["Logistic_excess"].extend(mc_elog.predict_proba(Xte)[:, 1].tolist())
        else:
            exc_clf_probs["Logistic_excess"].extend(np.full(len(te), base_rate_exc).tolist())

        oos_y_ret.extend(yte_r.tolist())
        oos_y_exc.extend(yte_e.tolist())
        oos_y_dir.extend(yte_d.tolist())
        oos_y_exc_dir.extend(yte_ed.tolist())
        oos_close.extend(curr_close[te].tolist())
        oos_dates.extend(bar_dates[te].tolist())
        oos_fold_ids.extend([fold_i + 1] * len(te))

    arr_y_ret = np.asarray(oos_y_ret, dtype=float)
    arr_y_exc = np.asarray(oos_y_exc, dtype=float)
    arr_y_dir = np.asarray(oos_y_dir, dtype=int)
    arr_y_exc_dir = np.asarray(oos_y_exc_dir, dtype=int)
    arr_close = np.asarray(oos_close, dtype=float)

    naive_metrics = _eval_regression("naive_persistence", arr_y_ret, np.asarray(reg_preds["naive_persistence"]), arr_close, 1.0, horizon=horizon)
    naive_price_rmse = max(naive_metrics["price_rmse"], 1e-9)
    naive_metrics["delta_rmse_vs_naive_pct"] = 0.0

    reg_metrics = [naive_metrics]
    for nm in ("Ridge", "Ridge_price_only", "ElasticNet", "HistGBM", "RandomForest"):
        reg_metrics.append(_eval_regression(nm, arr_y_ret, np.asarray(reg_preds[nm]), arr_close, naive_price_rmse, horizon=horizon))

    naive_exc_m = _eval_regression("naive_excess", arr_y_exc, np.asarray(exc_preds["naive_excess"]), arr_close, 1.0, target_kind="excess_return", horizon=horizon)
    naive_exc_rmse = max(naive_exc_m["price_rmse"], 1e-9)
    naive_exc_m["delta_rmse_vs_naive_pct"] = 0.0
    reg_metrics.append(naive_exc_m)
    reg_metrics.append(
        _eval_regression("Ridge_excess", arr_y_exc, np.asarray(exc_preds["Ridge_excess"]), arr_close, naive_exc_rmse, target_kind="excess_return", horizon=horizon)
    )

    clf_metrics = [_eval_classification(nm, arr_y_dir, np.asarray(clf_probs[nm])) for nm in ("majority_class", "LogisticRegression", "HistGBM_clf", "RandomForest_clf")]
    clf_metrics.extend(
        [_eval_classification(nm, arr_y_exc_dir, np.asarray(exc_clf_probs[nm]), target_kind="excess_dir") for nm in ("majority_excess", "Logistic_excess")]
    )

    # Select best non-baseline models strictly by OOS metrics (honest comparison vs naive!)
    raw_reg_candidates = [m for m in reg_metrics if m["target_kind"] == "raw_return" and m["model"] != "naive_persistence"]
    best_reg = min(raw_reg_candidates, key=lambda m: m["price_rmse"])
    raw_clf_candidates = [m for m in clf_metrics if m["target_kind"] == "raw_dir" and m["model"] != "majority_class"]
    best_clf = min(raw_clf_candidates, key=lambda m: m["log_loss"])

    # Refit best models on full completed history for n+1 forecast
    X_latest = feat_df[ALL_FEATURE_COLS].iloc[[-1]].to_numpy(dtype=float)
    X_latest_p = feat_df[TECHNICAL_FEATURE_COLS].iloc[[-1]].to_numpy(dtype=float)
    last_close = float(feat_df["current_close"].iloc[-1])
    last_bar_ts = str(feat_df.index[-1])

    next_ret_hat = 0.0
    if best_reg["model"] == "Ridge":
        a = _tune_ridge_alpha(X_all, y_ret, horizon=horizon)
        pipe = Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", RobustScaler()), ("m", Ridge(alpha=a))]).fit(X_all, y_ret)
        next_ret_hat = float(pipe.predict(X_latest)[0])
    elif best_reg["model"] == "Ridge_price_only":
        a = _tune_ridge_alpha(X_price, y_ret, horizon=horizon)
        pipe = Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", RobustScaler()), ("m", Ridge(alpha=a))]).fit(X_price, y_ret)
        next_ret_hat = float(pipe.predict(X_latest_p)[0])
    elif best_reg["model"] == "ElasticNet":
        ea, el = _tune_elasticnet(X_all, y_ret, horizon=horizon)
        pipe = Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", RobustScaler()), ("m", ElasticNet(alpha=ea, l1_ratio=el, max_iter=3000, random_state=42))]).fit(X_all, y_ret)
        next_ret_hat = float(pipe.predict(X_latest)[0])
    elif best_reg["model"] == "HistGBM":
        pipe = Pipeline([("imp", SimpleImputer(strategy="median")), ("m", HistGradientBoostingRegressor(max_depth=3, min_samples_leaf=20, l2_regularization=1.0, learning_rate=0.05, max_iter=80, random_state=42))]).fit(X_all, y_ret)
        next_ret_hat = float(pipe.predict(X_latest)[0])
    elif best_reg["model"] == "RandomForest":
        pipe = Pipeline([("imp", SimpleImputer(strategy="median")), ("m", RandomForestRegressor(max_depth=4, min_samples_leaf=15, n_estimators=120, random_state=42, n_jobs=1))]).fit(X_all, y_ret)
        next_ret_hat = float(pipe.predict(X_latest)[0])

    pred_clip = _horizon_return_clip(horizon, base=0.25, ceiling=0.65)
    eval_clip = _horizon_return_clip(horizon, base=0.35, ceiling=0.75)
    next_ret_hat = float(np.clip(next_ret_hat, -pred_clip, pred_clip))
    next_close_hat = last_close * (1.0 + next_ret_hat)
    oos_band = float(best_reg["price_rmse"])

    prob_up = float(np.mean(y_dir))
    if len(np.unique(y_dir)) == 2:
        if best_clf["model"] == "LogisticRegression":
            c = _tune_logreg_c(X_all, y_dir, horizon=horizon)
            cp = Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", RobustScaler()), ("m", _make_logreg(c))]).fit(X_all, y_dir)
            prob_up = float(cp.predict_proba(X_latest)[0, 1])
        elif best_clf["model"] == "HistGBM_clf":
            cp = Pipeline([("imp", SimpleImputer(strategy="median")), ("m", HistGradientBoostingClassifier(max_depth=3, min_samples_leaf=20, l2_regularization=1.0, learning_rate=0.05, max_iter=80, random_state=42))]).fit(X_all, y_dir)
            prob_up = float(cp.predict_proba(X_latest)[0, 1])
        elif best_clf["model"] == "RandomForest_clf":
            cp = Pipeline([("imp", SimpleImputer(strategy="median")), ("m", RandomForestClassifier(max_depth=4, min_samples_leaf=15, n_estimators=120, random_state=42, n_jobs=1))]).fit(X_all, y_dir)
            prob_up = float(cp.predict_proba(X_latest)[0, 1])

    oos_df = pd.DataFrame(
        {
            "timestamp_utc": oos_dates,
            "fold": oos_fold_ids,
            "current_close": arr_close,
            "actual_ret": arr_y_ret,
            "actual_close": arr_close * (1.0 + arr_y_ret),
            "pred_ret_naive": reg_preds["naive_persistence"],
            "pred_ret_best": reg_preds[best_reg["model"]],
            "pred_close_best": arr_close * (1.0 + np.clip(reg_preds[best_reg["model"]], -eval_clip, eval_clip)),
            "actual_dir": arr_y_dir,
            "prob_up_best": clf_probs[best_clf["model"]],
            "actual_excess_ret": arr_y_exc,
            "pred_excess_ridge": exc_preds["Ridge_excess"],
        }
    )

    ridge_excess_m = next((m for m in reg_metrics if m["model"] == "Ridge_excess"), {})
    log_excess_m = next((m for m in clf_metrics if m["model"] == "Logistic_excess"), {})
    maj_clf_m = next((m for m in clf_metrics if m["model"] == "majority_class"), {})

    return {
        "ticker": ticker,
        "horizon": horizon,
        "status": "ok",
        "status_message": "",
        "n_trainable": int(len(trainable)),
        "n_oos": int(len(oos_df)),
        "sent_coverage_pct": sent_coverage_pct,
        "fold_bounds": fold_bounds,
        "regression_metrics": reg_metrics,
        "classification_metrics": clf_metrics,
        "oos_predictions": oos_df,
        "next_forecast": {
            "horizon": horizon,
            "last_bar_utc": last_bar_ts,
            "last_close": round(last_close, 4),
            "pred_close": round(next_close_hat, 4),
            "pred_ret_pct": round(next_ret_hat * 100.0, 3),
            "oos_rmse_band": round(oos_band, 4),
            "band_low": round(max(0.0, next_close_hat - oos_band), 4),
            "band_high": round(next_close_hat + oos_band, 4),
            "prob_up": round(prob_up, 4),
            "best_reg_model": best_reg["model"],
            "best_clf_model": best_clf["model"],
            "oos_price_rmse_pct": best_reg["price_rmse_pct"],
            "oos_delta_rmse_vs_naive_pct": best_reg["delta_rmse_vs_naive_pct"],
            "oos_mae_native": best_reg["mae_native"],
            "oos_scale_sanity_1_minus_mape_pct": best_reg["scale_sanity_1_minus_mape_pct"],
            "oos_spearman_ic": best_reg["spearman_ic"],
            "oos_roc_auc": best_clf["roc_auc"],
            "oos_balanced_acc": best_clf["balanced_accuracy"],
            "oos_brier": best_clf["brier"],
            "oos_log_loss": best_clf["log_loss"],
            "oos_calib_gap": best_clf["calibration"]["calibration_gap"],
            "majority_brier": maj_clf_m.get("brier", 0.25),
            "majority_log_loss": maj_clf_m.get("log_loss", 0.6931),
            "excess_delta_rmse_pct": ridge_excess_m.get("delta_rmse_vs_naive_pct", 0.0) if bench_ok else 0.0,
            "excess_roc_auc": log_excess_m.get("roc_auc", 0.5) if bench_ok else 0.5,
            "excess_spearman_ic": ridge_excess_m.get("spearman_ic", 0.0) if bench_ok else 0.0,
            "bench_available": bench_ok,
        },
    }
