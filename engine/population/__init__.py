"""Weighted measurements in common units and paired synthetic probes."""
import numpy as np


def weighted_stats(values, weights):
    x = np.asarray(values, dtype=float)
    w = np.asarray(weights, dtype=float)
    if (x.ndim != 2 or w.shape != (len(x),) or not np.isfinite(x).all() or
            not np.isfinite(w).all() or np.any(w < 0) or not np.isfinite(w.sum()) or w.sum() <= 0):
        raise ValueError("invalid measurement matrix or weights")
    w = w / w.sum()
    mean = w @ x
    centered = x - mean
    covariance = (centered.T * w) @ centered
    sd = np.sqrt(covariance.diagonal())
    scale = np.outer(sd, sd)
    correlation = np.divide(covariance, scale, out=np.full_like(scale, np.nan), where=scale > 0)
    quantiles = []
    for column in x.T:
        order = column.argsort()
        cumulative = np.cumsum(w[order])
        quantiles.append(column[np.array(order)[np.searchsorted(cumulative, [.05, .5, .95])]])
    return {"mean": mean, "covariance": covariance, "correlation": correlation,
            "effective_size": float(1 / (w @ w)), "quantiles": np.array(quantiles).T}


def calibration(training, training_weights, holdout, holdout_weights):
    fitted = weighted_stats(training, training_weights)
    observed = weighted_stats(holdout, holdout_weights)
    if fitted["mean"].shape != observed["mean"].shape:
        raise ValueError("measurement dimensions differ")
    return {key: fitted[key] - observed[key]
            for key in ("mean", "covariance", "correlation", "quantiles")}


def paired_probe(landmarks, targets):
    shoulder = landmarks["right_arm"]
    elbow = landmarks["right_elbow"]
    wrist = landmarks["right_hand"]
    upper = np.linalg.norm(shoulder - elbow, axis=-1)
    lower = np.linalg.norm(elbow - wrist, axis=-1)
    distances = np.linalg.norm(shoulder[:, None, :] - np.asarray(targets)[None, :, :], axis=-1)
    if not np.isfinite(distances).all() or not np.isfinite(upper + lower).all():
        raise ValueError("nonfinite reach geometry")
    return np.minimum((upper + lower)[:, None] - distances, distances - abs(upper - lower)[:, None])
