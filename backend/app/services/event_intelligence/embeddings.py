"""Semantic embeddings via SentenceTransformers (all-MiniLM-L6-v2) and cosine novelty retrieval."""
import hashlib
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.core.config import get_settings

_MODEL_CACHE: Dict[str, Any] = {}


def _deterministic_ngram_embed(texts: List[str], dim: int = 384) -> np.ndarray:
    """Offline deterministic hashed char-trigram projection used only if SentenceTransformer cannot load."""
    vecs = np.zeros((len(texts), dim), dtype=np.float32)
    for row_idx, txt in enumerate(texts):
        clean = f" {txt.lower()} "
        if len(clean) < 3:
            vecs[row_idx, 0] = 1.0
            continue
        for i in range(len(clean) - 2):
            gram = clean[i : i + 3]
            h = int(hashlib.md5(gram.encode("utf-8")).hexdigest()[:8], 16)
            col = h % dim
            sign = 1.0 if ((h >> 8) & 1) == 0 else -1.0
            vecs[row_idx, col] += sign
        norm = float(np.linalg.norm(vecs[row_idx]))
        if norm > 0:
            vecs[row_idx] /= norm
    return vecs


def _load_sentence_transformer(model_name: str):
    if model_name in _MODEL_CACHE:
        return _MODEL_CACHE[model_name]
    from sentence_transformers import SentenceTransformer

    # Prefer local cache if offline or load cleanly
    model = SentenceTransformer(model_name)
    _MODEL_CACHE[model_name] = model
    return model


def compute_template_embeddings(
    templates: List[Dict[str, Any]],
    embeddings_npz_path: Path,
) -> Dict[str, Any]:
    """Generate normalized embeddings for unique templates, compute semantic novelty, and store locally."""
    settings = get_settings()
    if not templates:
        return {"backend": "none", "vectors": {}, "novelty_scores": {}}

    texts = [str(t["template_text"]) for t in templates]
    event_ids = [str(t["event_id"]) for t in templates]

    backend_used = settings.embedding_model_name
    try:
        if os.environ.get("LOGPULSE_OFFLINE_EMBEDDINGS") == "1":
            raise RuntimeError("Offline embedding mode forced")
        model = _load_sentence_transformer(settings.embedding_model_name)
        mat = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        mat = np.asarray(mat, dtype=np.float32)
    except Exception:
        if not settings.allow_offline_embedding_fallback:
            raise
        backend_used = "offline_char_ngram_384d"
        mat = _deterministic_ngram_embed(texts, dim=384)

    # Separate reference template vectors (seen in reference split) vs all templates
    ref_indices = [
        i for i, t in enumerate(templates) if t.get("reference_count", 0) > 0 or not t.get("is_novel", False)
    ]
    ref_mat = mat[ref_indices] if ref_indices else None

    novelty_scores: Dict[str, float] = {}
    for idx, eid in enumerate(event_ids):
        if ref_mat is None or len(ref_indices) == 0:
            novelty_scores[eid] = 0.0
            continue
        if idx in ref_indices:
            novelty_scores[eid] = 0.0
            continue
        sims = np.dot(ref_mat, mat[idx])
        max_sim = float(np.max(sims)) if len(sims) else 0.0
        novelty_scores[eid] = round(max(0.0, min(1.0, 1.0 - max_sim)), 4)

    embeddings_npz_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        embeddings_npz_path,
        event_ids=np.array(event_ids),
        templates=np.array(texts),
        vectors=mat,
    )

    return {
        "backend": backend_used,
        "count": len(event_ids),
        "novelty_scores": novelty_scores,
        "embeddings_path": str(embeddings_npz_path),
    }


def search_similar_templates(
    query_text: str,
    embeddings_npz_path: Path,
    top_k: int = 5,
    exclude_event_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Retrieve semantically closest templates from stored vector artifact."""
    if not embeddings_npz_path.exists():
        return []
    data = np.load(embeddings_npz_path, allow_pickle=False)
    event_ids = data["event_ids"].tolist()
    templates = data["templates"].tolist()
    vectors = np.asarray(data["vectors"], dtype=np.float32)
    if len(event_ids) == 0:
        return []

    settings = get_settings()
    try:
        if os.environ.get("LOGPULSE_OFFLINE_EMBEDDINGS") == "1":
            raise RuntimeError("Offline embedding mode forced")
        model = _load_sentence_transformer(settings.embedding_model_name)
        q_vec = np.asarray(
            model.encode([query_text], normalize_embeddings=True, show_progress_bar=False)[0],
            dtype=np.float32,
        )
    except Exception:
        q_vec = _deterministic_ngram_embed([query_text], dim=vectors.shape[1])[0]

    sims = np.dot(vectors, q_vec)
    ranked = np.argsort(-sims)
    hits: List[Dict[str, Any]] = []
    for idx in ranked:
        eid = str(event_ids[idx])
        if exclude_event_id and eid == exclude_event_id:
            continue
        hits.append(
            {
                "event_id": eid,
                "template_text": str(templates[idx]),
                "cosine_similarity": round(float(sims[idx]), 4),
            }
        )
        if len(hits) >= top_k:
            break
    return hits
