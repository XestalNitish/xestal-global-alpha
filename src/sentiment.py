"""Multilingual sentiment scoring with deterministic script routing and sequential CPU HF loading.

Model routing verified live in Phase 0:
  - en    -> ProsusAI/finbert (id2label: {0: positive, 1: negative, 2: neutral})
  - ko    -> snunlp/KR-FinBert-SC (id2label: {0: negative, 1: neutral, 2: positive})
  - multi -> cardiffnlp/twitter-xlm-roberta-base-sentiment (id2label: {0: negative, 1: neutral, 2: positive})

Always reads `model.config.id2label` dynamically and frees memory (`del` + `gc.collect()`)
between language buckets to run safely on 16 GB RAM / CPU-only hardware.
"""

from __future__ import annotations

import gc
import logging
import math
import os
import re
from typing import Dict, List, Optional, Tuple

import pandas as pd

from src.config import HF_MODELS
from src.validator import MarketItem

logger = logging.getLogger(__name__)

_HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
_CJK_JP_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097f]")
_OTHER_NON_LATIN_RE = re.compile(r"[\u0400-\u04ff\u0600-\u06ff\u0e00-\u0e7f\u0590-\u05ff]")
_NON_EN_LATIN_DIACRITIC_RE = re.compile(r"[äöüßéèêëàâîïôùûçñáíóúãõœæøå]", re.IGNORECASE)
_NON_EN_HINTS = {"de", "fr", "es", "pt", "it", "nl", "pl", "tr", "zh", "ja", "hi", "ru", "ar", "vi", "id", "th"}


def detect_language_bucket(text: str, language_hint: Optional[str] = None) -> str:
    """Route text deterministically to 'ko', 'multi', or 'en' Hugging Face bucket."""
    if not text:
        return "en"
    if len(_HANGUL_RE.findall(text)) >= 2:
        return "ko"
    if (
        len(_CJK_JP_RE.findall(text)) >= 2
        or len(_DEVANAGARI_RE.findall(text)) >= 2
        or len(_OTHER_NON_LATIN_RE.findall(text)) >= 2
    ):
        return "multi"
    hint = (language_hint or "").lower().split("-")[0]
    if hint == "ko":
        return "ko"
    if hint in _NON_EN_HINTS:
        return "multi"
    if len(_NON_EN_LATIN_DIACRITIC_RE.findall(text)) >= 2:
        return "multi"
    return "en"


def compute_engagement_weight(item: MarketItem) -> float:
    """Compute bounded engagement weight using ONLY natively non-null engagement fields.

    Returns 1.0 when no engagement counts exist (news/filings/nullable social fields).
    NEVER fabricates missing likes/reposts/views/followers.
    """
    bonus = 0.0
    if item.likes is not None and item.likes > 0:
        bonus += 0.25 * math.log1p(item.likes)
    if item.reposts is not None and item.reposts > 0:
        bonus += 0.35 * math.log1p(item.reposts)
    if item.comments is not None and item.comments > 0:
        bonus += 0.15 * math.log1p(item.comments)
    if item.views is not None and item.views > 0:
        bonus += 0.08 * math.log1p(item.views)
    if item.author_followers is not None and item.author_followers > 0:
        bonus += 0.06 * math.log1p(item.author_followers)
    return round(min(1.0 + bonus, 6.0), 4)


def _score_bucket_with_hf(
    model_name: str,
    texts: List[str],
    *,
    batch_size: int = 16,
    max_length: int = 256,
) -> Tuple[List[Dict], str]:
    """Load one HF model on CPU, score `texts` in batches, then free memory cleanly."""
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tokenizer = None
    model = None
    results: List[Dict] = []
    status = "ok"
    try:
        logger.info("Loading HF model on CPU: %s (%d items)", model_name, len(texts))
        # Prefer local cache first to prevent slow hub checks / hf-xet stalls on Windows
        try:
            tokenizer = AutoTokenizer.from_pretrained(model_name, local_files_only=True)
            model = AutoModelForSequenceClassification.from_pretrained(model_name, local_files_only=True)
        except Exception:
            os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
            tokenizer = AutoTokenizer.from_pretrained(model_name)
            model = AutoModelForSequenceClassification.from_pretrained(model_name)
        model.to("cpu")
        model.eval()

        id2label_raw = getattr(model.config, "id2label", None) or {}
        id2label = {int(k): str(v).lower() for k, v in id2label_raw.items()}
        pos_idx = next((i for i, lbl in id2label.items() if "pos" in lbl), None)
        neg_idx = next((i for i, lbl in id2label.items() if "neg" in lbl), None)
        neu_idx = next((i for i, lbl in id2label.items() if "neu" in lbl), None)
        if pos_idx is None or neg_idx is None:
            raise ValueError(f"Unexpected id2label for {model_name}: {id2label}")

        with torch.no_grad():
            for start in range(0, len(texts), batch_size):
                batch = texts[start : start + batch_size]
                enc = tokenizer(
                    batch,
                    padding=True,
                    truncation=True,
                    max_length=max_length,
                    return_tensors="pt",
                )
                logits = model(**enc).logits
                probs = torch.softmax(logits, dim=-1).cpu().numpy()
                for row in probs:
                    p_pos = float(row[pos_idx])
                    p_neg = float(row[neg_idx])
                    p_neu = float(row[neu_idx]) if neu_idx is not None else max(0.0, 1.0 - p_pos - p_neg)
                    score = p_pos - p_neg
                    conf = max(p_pos, p_neg, p_neu)
                    if p_pos >= p_neg and p_pos >= p_neu:
                        lbl = "positive"
                    elif p_neg >= p_pos and p_neg >= p_neu:
                        lbl = "negative"
                    else:
                        lbl = "neutral"
                    results.append(
                        {
                            "text_sentiment": round(score, 5),
                            "prob_pos": round(p_pos, 5),
                            "prob_neg": round(p_neg, 5),
                            "prob_neu": round(p_neu, 5),
                            "confidence": round(conf, 5),
                            "sentiment_label": lbl,
                            "sentiment_model": model_name,
                        }
                    )
    except Exception as exc:
        logger.warning("HF scoring failed for %s: %s", model_name, exc)
        status = f"error:{type(exc).__name__}"
        results = [
            {
                "text_sentiment": None,
                "prob_pos": None,
                "prob_neg": None,
                "prob_neu": None,
                "confidence": None,
                "sentiment_label": "unscored",
                "sentiment_model": f"{model_name} (unavailable)",
            }
            for _ in texts
        ]
    finally:
        if model is not None:
            del model
        if tokenizer is not None:
            del tokenizer
        gc.collect()
        try:
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    return results, status


def _blend_crowd_sentiment(
    text_sent: Optional[float],
    crowd_sentiment: Optional[str],
    *,
    crowd_weight: float = 0.25,
) -> Optional[float]:
    """Blend native user crowd tag (e.g. Stocktwits Bullish/Bearish) when present."""
    crowd_map = {"bullish": 1.0, "neutral": 0.0, "bearish": -1.0}
    c_val = crowd_map.get(crowd_sentiment or "")
    if text_sent is None and c_val is None:
        return None
    if text_sent is None:
        return c_val
    if c_val is None:
        return text_sent
    return round((1.0 - crowd_weight) * text_sent + crowd_weight * c_val, 5)


def score_items(
    items: List[MarketItem],
    *,
    skip_sentiment: bool = False,
    batch_size: int = 16,
) -> Tuple[pd.DataFrame, Dict[str, str]]:
    """Score all validated MarketItems sequentially by language bucket on CPU."""
    columns = [
        "item_id",
        "ticker",
        "source",
        "source_type",
        "publisher",
        "title",
        "text",
        "url",
        "published_utc",
        "timestamp_precision",
        "language_bucket",
        "likes",
        "reposts",
        "views",
        "comments",
        "author_followers",
        "crowd_sentiment",
        "text_sentiment",
        "effective_sentiment",
        "prob_pos",
        "prob_neg",
        "prob_neu",
        "confidence",
        "sentiment_label",
        "sentiment_model",
        "engagement_weight",
    ]
    if not items:
        return pd.DataFrame(columns=columns), {"status": "no_items"}

    rows: List[Dict] = []
    buckets: Dict[str, List[int]] = {"en": [], "ko": [], "multi": []}

    for idx, item in enumerate(items):
        combined = f"{item.title}. {item.text}" if item.text and item.text != item.title else item.title
        bucket = detect_language_bucket(combined, item.language_hint)
        buckets[bucket].append(idx)
        rows.append(
            {
                "item_id": item.item_id,
                "ticker": item.ticker,
                "source": item.source,
                "source_type": item.source_type,
                "publisher": item.publisher,
                "title": item.title,
                "text": item.text,
                "url": item.url,
                "published_utc": item.published_utc,
                "timestamp_precision": item.timestamp_precision,
                "language_bucket": bucket,
                "likes": item.likes,
                "reposts": item.reposts,
                "views": item.views,
                "comments": item.comments,
                "author_followers": item.author_followers,
                "crowd_sentiment": item.crowd_sentiment,
                "text_sentiment": None,
                "effective_sentiment": None,
                "prob_pos": None,
                "prob_neg": None,
                "prob_neu": None,
                "confidence": None,
                "sentiment_label": "skipped" if skip_sentiment else "pending",
                "sentiment_model": "skipped" if skip_sentiment else "",
                "engagement_weight": compute_engagement_weight(item),
                "_combined_text": combined[:1000],
            }
        )

    model_status: Dict[str, str] = {}
    if skip_sentiment:
        model_status["mode"] = "skipped"
    else:
        for bucket in ("en", "ko", "multi"):
            idxs = buckets[bucket]
            if not idxs:
                model_status[bucket] = "unused"
                continue
            texts = [rows[i]["_combined_text"] for i in idxs]
            scored, st = _score_bucket_with_hf(HF_MODELS[bucket], texts, batch_size=batch_size)
            model_status[bucket] = f"{HF_MODELS[bucket]}:{st}:{len(idxs)}"
            for i, res in zip(idxs, scored):
                rows[i].update(res)

    for r in rows:
        r.pop("_combined_text", None)
        r["effective_sentiment"] = _blend_crowd_sentiment(r["text_sentiment"], r["crowd_sentiment"])

    df = pd.DataFrame(rows)
    df["published_utc"] = pd.to_datetime(df["published_utc"], utc=True)
    return df[columns], model_status
