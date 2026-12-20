"""FastAPI backend powering the Xestal Global Alpha institutional terminal UI.

Security guarantees:
  - Binds to 127.0.0.1 by default (localhost only).
  - Never returns or logs API tokens (masked configured/unset status only).
  - Strict slug regex + resolved path containment checks against traversal.
  - Redacts secrets from every streamed job log line and error message.
"""

from __future__ import annotations

import csv
import io
import re
import threading
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Literal, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src import __version__
from src.branding import AUTHOR_LINKS, LIVE_PROJECTS, compute_verdict_and_move_range
from src.config import CACHE_DIR, DATA_RUNS_DIR, PRESETS, REPORTS_RUNS_DIR, Settings, ensure_dirs
from src.pipeline import run_pipeline
from src.research_data import get_structured_research
from src.secrets_helper import install_log_redaction_filter, redact_sensitive_text
from src.utils import read_json

STATIC_DIR = Path(__file__).resolve().parent / "ui" / "static"
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_SLUG_RE = re.compile(r"^[A-Za-z0-9_\-]{3,120}$")
_ALLOWED_CSVS = {
    "next_bar_forecast": "next_bar_forecast.csv",
    "ticker_summary": "ticker_summary.csv",
    "scored_items": "scored_items.csv",
    "after_hours_snapshot": "after_hours_snapshot.csv",
    "resolved_assets": "resolved_assets.csv",
}

install_log_redaction_filter()

app = FastAPI(title="Xestal Global Alpha", version=__version__)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
if ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")

# Thread-safe in-memory job registry (lightweight single-user local server)
_JOBS_LOCK = threading.Lock()
_JOBS: Dict[str, Dict[str, Any]] = {}


class RunJobRequest(BaseModel):
    tickers: str = Field(..., min_length=1, max_length=500, description="Comma-separated symbols or company names")
    interval: Literal["1d", "1h"] = "1d"
    horizon: int = Field(default=1, ge=1, le=20, description="Forecast horizon in bars/days (1 to 20)")
    mode: Literal["live", "cached"] = "live"
    skip_sentiment: bool = False
    use_apify: bool = False
    use_exa: bool = False


def _validate_slug(slug: str) -> str:
    if not _SLUG_RE.match(slug):
        raise HTTPException(status_code=400, detail="Invalid run slug format.")
    return slug


def _safe_child(base: Path, *parts: str) -> Path:
    base_resolved = base.resolve()
    target = base.joinpath(*parts).resolve()
    if not target.is_relative_to(base_resolved):
        raise HTTPException(status_code=400, detail="Invalid path.")
    return target


def _read_csv_rows(path: Path, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        for i, row in enumerate(reader):
            if limit is not None and i >= limit:
                break
            rows.append(dict(row))
    return rows


def _cache_stats() -> Dict[str, Any]:
    ensure_dirs()
    out: Dict[str, Any] = {}
    for sub in ("prices", "news_free", "apify"):
        d = CACHE_DIR / sub
        if not d.exists():
            out[sub] = {"files": 0, "size_kb": 0.0}
            continue
        files = [f for f in d.rglob("*") if f.is_file()]
        total_bytes = sum(f.stat().st_size for f in files)
        info: Dict[str, Any] = {"files": len(files), "size_kb": round(total_bytes / 1024.0, 1)}
        if sub == "apify":
            cf = d / "cumulative_items.json"
            if cf.exists():
                try:
                    items = read_json(cf)
                    info["items"] = len(items) if isinstance(items, list) else 0
                    by_src: Dict[str, int] = {}
                    for it in items:
                        if isinstance(it, dict):
                            k = str(it.get("source") or "unknown")
                            by_src[k] = by_src.get(k, 0) + 1
                    info["by_source"] = dict(sorted(by_src.items()))
                except Exception:
                    info["items"] = 0
        out[sub] = info
    sec_file = CACHE_DIR / "sec_company_tickers.json"
    out["sec_tickers"] = {
        "exists": sec_file.exists(),
        "size_kb": round(sec_file.stat().st_size / 1024.0, 1) if sec_file.exists() else 0.0,
    }
    return out


def _coerce_summary_row(r: Dict[str, Any]) -> Dict[str, Any]:
    num_fields = {
        "horizon_bars", "last_close", "pred_close", "pred_ret_pct", "band_low", "band_high",
        "oos_rmse_band", "prob_up", "after_hours_count", "after_hours_mean_sent", "bars_clean",
        "sent_coverage_pct", "oos_price_rmse_pct", "oos_delta_rmse_vs_naive_pct", "oos_mae_native",
        "oos_scale_sanity_1_minus_mape_pct", "oos_spearman_ic", "oos_roc_auc", "oos_balanced_acc",
        "oos_brier", "oos_log_loss", "majority_brier", "majority_log_loss", "oos_calib_gap",
        "excess_delta_rmse_pct", "excess_roc_auc", "excess_spearman_ic", "rsi_14", "atr_14_pct",
        "S2", "S1", "P", "R1", "R2", "swing_low", "swing_high",
    }
    out = dict(r)
    for k in num_fields:
        if k in out:
            v = out[k]
            if v is None or v == "":
                out[k] = None
            else:
                try:
                    out[k] = float(v)
                except Exception:
                    pass
    if "bench_available" in out and isinstance(out["bench_available"], str):
        out["bench_available"] = out["bench_available"].strip().lower() in ("true", "1", "yes")
    return out


def _run_job_worker(job_id: str, req: RunJobRequest) -> None:
    settings = Settings.from_env()
    secret_tuple = (settings.apify_token, settings.exa_api_key)

    def _log(level: str, msg: str) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).strftime("%H:%M:%SZ"),
            "level": level,
            "msg": redact_sensitive_text(msg, secret_tuple),
        }
        with _JOBS_LOCK:
            job = _JOBS.get(job_id)
            if job is not None:
                job["logs"].append(entry)

    def _progress(stage: str, pct: int, msg: str) -> None:
        with _JOBS_LOCK:
            job = _JOBS.get(job_id)
            if job is not None:
                job["stage"] = stage
                job["pct"] = pct
                job["message"] = redact_sensitive_text(msg, secret_tuple)

    with _JOBS_LOCK:
        _JOBS[job_id]["status"] = "running"
        _JOBS[job_id]["started_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    tickers = [t.strip() for t in req.tickers.split(",") if t.strip()]
    if not tickers:
        with _JOBS_LOCK:
            _JOBS[job_id]["status"] = "failed"
            _JOBS[job_id]["error"] = "No valid tickers provided."
        return

    try:
        res = run_pipeline(
            tickers,
            interval=req.interval,
            horizon=req.horizon,
            mode=req.mode,
            skip_sentiment=req.skip_sentiment,
            use_apify=req.use_apify,
            use_exa=req.use_exa,
            progress_cb=_progress,
            log_cb=_log,
        )
        slug = res["manifest"]["run_slug"]
        with _JOBS_LOCK:
            _JOBS[job_id]["status"] = "completed"
            _JOBS[job_id]["stage"] = "done"
            _JOBS[job_id]["pct"] = 100
            _JOBS[job_id]["run_slug"] = slug
            _JOBS[job_id]["finished_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception as exc:
        safe_err = redact_sensitive_text(f"{type(exc).__name__}: {exc}", secret_tuple)
        _log("ERROR", safe_err)
        with _JOBS_LOCK:
            _JOBS[job_id]["status"] = "failed"
            _JOBS[job_id]["stage"] = "error"
            _JOBS[job_id]["error"] = safe_err
            _JOBS[job_id]["finished_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    idx_file = STATIC_DIR / "index.html"
    if not idx_file.exists():
        raise HTTPException(status_code=500, detail="UI static assets missing.")
    return FileResponse(idx_file)


@app.get("/api/health")
def api_health() -> Dict[str, Any]:
    settings = Settings.from_env()
    return {
        "name": "Xestal Global Alpha",
        "version": __version__,
        "runtime": "CPU-only (Windows uv)",
        "presets": PRESETS,
        "plugins": {
            "apify_configured": bool(settings.apify_token and settings.apify_actor_id),
            "apify_token_set": bool(settings.apify_token),
            "apify_proxy_group": settings.apify_proxy_group,
            "exa_configured": bool(settings.exa_api_key),
        },
        "secret_status": settings.secret_status(),
        "cache": _cache_stats(),
        "author_links": AUTHOR_LINKS,
        "live_projects": LIVE_PROJECTS,
    }


@app.get("/api/research")
def api_research() -> Dict[str, Any]:
    return get_structured_research()


@app.get("/api/runs")
def api_list_runs() -> Dict[str, Any]:
    ensure_dirs()
    runs: List[Dict[str, Any]] = []
    for child in sorted(DATA_RUNS_DIR.iterdir(), key=lambda p: p.name, reverse=True):
        if not child.is_dir():
            continue
        mf = child / "manifest.json"
        if not mf.exists():
            continue
        try:
            m = read_json(mf)
        except Exception:
            continue
        rep_exists = (REPORTS_RUNS_DIR / child.name / "report.html").exists()
        runs.append(
            {
                "run_slug": m.get("run_slug", child.name),
                "generated_utc": m.get("generated_utc", ""),
                "mode": m.get("mode", ""),
                "interval": m.get("interval", ""),
                "horizon": m.get("horizon", 1),
                "skip_sentiment": bool(m.get("skip_sentiment", False)),
                "source_tier": m.get("source_tier", "Free News-Only"),
                "tickers_resolved": m.get("tickers_resolved", []),
                "optional_plugins": m.get("optional_plugins", {}),
                "validation_stats": m.get("validation_stats", {}),
                "has_report": rep_exists,
                "has_ui_bundle": (child / "ui_bundle.json").exists(),
            }
        )
    return {"runs": runs, "cache": _cache_stats()}


@app.get("/api/runs/{slug}")
def api_get_run(slug: str) -> Dict[str, Any]:
    safe_slug = _validate_slug(slug)
    run_dir = _safe_child(DATA_RUNS_DIR, safe_slug)
    if not run_dir.exists() or not (run_dir / "manifest.json").exists():
        raise HTTPException(status_code=404, detail="Run not found.")

    manifest = read_json(run_dir / "manifest.json")
    summary = []
    for raw_r in _read_csv_rows(run_dir / "ticker_summary.csv"):
        r = _coerce_summary_row(raw_r)
        vd = compute_verdict_and_move_range(
            position=str(r.get("position", "Flat / No Trade")),
            last_close=r.get("last_close"),
            pred_close=r.get("pred_close"),
            band_low=r.get("band_low"),
            band_high=r.get("band_high"),
            currency=str(r.get("currency", "")),
        )
        r["verdict"] = vd["verdict"]
        r["model_tilt"] = vd["tilt"]
        r["upside_ccy"] = vd["upside_ccy"]
        r["upside_pct"] = vd["upside_pct"]
        r["downside_ccy"] = vd["downside_ccy"]
        r["downside_pct"] = vd["downside_pct"]
        r["move_caveat"] = vd["caveat"]
        summary.append(r)
    forecast = [_coerce_summary_row(r) for r in _read_csv_rows(run_dir / "next_bar_forecast.csv")]
    resolved = _read_csv_rows(run_dir / "resolved_assets.csv")
    oos_metrics = read_json(run_dir / "oos_metrics.json") if (run_dir / "oos_metrics.json").exists() else {}
    ui_bundle = read_json(run_dir / "ui_bundle.json") if (run_dir / "ui_bundle.json").exists() else {}
    after_hours = _read_csv_rows(run_dir / "after_hours_snapshot.csv", limit=100)
    scored_preview = _read_csv_rows(run_dir / "scored_items.csv", limit=150)

    # Graceful compatibility if older run lacked ui_bundle.json
    if not ui_bundle and summary:
        for s_row in summary:
            tk = str(s_row["ticker"])
            ui_bundle[tk] = {
                "ohlcv_tail": [],
                "oos_series": [],
                "analytics": {
                    "pivots": {k: s_row.get(k, 0.0) for k in ("S2", "S1", "P", "R1", "R2")},
                    "swings": {"swing_low": s_row.get("swing_low"), "swing_high": s_row.get("swing_high")},
                    "rsi_14": s_row.get("rsi_14", 50.0),
                    "rsi_regime": s_row.get("rsi_regime", ""),
                    "atr_14_pct": s_row.get("atr_14_pct", 0.0),
                    "divergence_badge": s_row.get("divergence_badge", ""),
                    "position": s_row.get("position", "Flat / No Trade"),
                    "position_reason": s_row.get("position_reason", ""),
                    "top_bullish_catalysts": [],
                    "top_bearish_catalysts": [],
                    "after_hours_count": int(s_row.get("after_hours_count") or 0),
                    "after_hours_mean_sent": s_row.get("after_hours_mean_sent"),
                },
                "after_hours_items": [r for r in after_hours if r.get("ticker") == tk][:20],
            }

    return {
        "manifest": manifest,
        "resolved_assets": resolved,
        "summary": summary,
        "forecast": forecast,
        "oos_metrics": oos_metrics,
        "ticker_artifacts": ui_bundle,
        "after_hours_snapshot": after_hours,
        "scored_items_preview": scored_preview,
        "has_report": (REPORTS_RUNS_DIR / safe_slug / "report.html").exists(),
    }


@app.get("/api/runs/{slug}/report")
def api_get_report(slug: str) -> FileResponse:
    safe_slug = _validate_slug(slug)
    rep_file = _safe_child(REPORTS_RUNS_DIR, safe_slug, "report.html")
    if not rep_file.exists():
        raise HTTPException(status_code=404, detail="Report HTML not found.")
    return FileResponse(rep_file, media_type="text/html")


@app.get("/api/runs/{slug}/csv/{kind}")
def api_get_csv(slug: str, kind: str) -> FileResponse:
    safe_slug = _validate_slug(slug)
    fname = _ALLOWED_CSVS.get(kind)
    if not fname:
        raise HTTPException(status_code=404, detail="Unknown CSV artifact.")
    fpath = _safe_child(DATA_RUNS_DIR, safe_slug, fname)
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="CSV artifact not found.")
    return FileResponse(fpath, media_type="text/csv", filename=f"{safe_slug}_{fname}")


@app.post("/api/jobs", status_code=202)
def api_create_job(req: RunJobRequest) -> Dict[str, Any]:
    with _JOBS_LOCK:
        active = next((j for j in _JOBS.values() if j["status"] in ("queued", "running")), None)
        if active is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Another analysis job is already running ({active['job_id']}). Wait for completion.",
            )
        job_id = uuid.uuid4().hex[:10]
        _JOBS[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "stage": "queued",
            "pct": 0,
            "message": "Queued pipeline job...",
            "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "started_utc": None,
            "finished_utc": None,
            "run_slug": None,
            "error": None,
            "request": req.model_dump(),
            "logs": deque(maxlen=250),
        }
    t = threading.Thread(target=_run_job_worker, args=(job_id, req), daemon=True)
    t.start()
    return {"job_id": job_id, "status": "queued"}


@app.get("/api/jobs")
def api_list_jobs() -> Dict[str, Any]:
    with _JOBS_LOCK:
        items = [
            {k: (list(v) if k == "logs" else v) for k, v in j.items()}
            for j in sorted(_JOBS.values(), key=lambda x: x["created_utc"], reverse=True)[:15]
        ]
    return {"jobs": items}


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> Dict[str, Any]:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        return {k: (list(v) if k == "logs" else v) for k, v in job.items()}


def main() -> None:
    import uvicorn

    ensure_dirs()
    install_log_redaction_filter()
    uvicorn.run("src.server:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    main()
