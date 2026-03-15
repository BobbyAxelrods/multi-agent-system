"""
Support search tools — PUBLIC, no authentication required.

Exposes tools for querying the product support knowledge base:
    query_installation_guide  — step-by-step installation and setup instructions
    query_product_guideline   — product usage guidelines, best practices, FAQs

Uses a SEPARATE RAG corpus from the product sales corpus:
    RAG_CORPUS_NAME        → product pricing, features, plans (sales use)
    RAG_SUPPORT_CORPUS_NAME → installation guides, technical docs, how-tos (support use)

  ┌──────────────────────────┬──────────────────┬────────────┬────────────────────────────────────────┐
  │           Tool           │      Agent       │    Auth    │               Reason                   │
  ├──────────────────────────┼──────────────────┼────────────┼────────────────────────────────────────┤
  │ query_installation_guide │ support_agent    │ No         │ Customers need self-serve setup help   │
  │ query_product_guideline  │ support_agent    │ No         │ Customers need usage/feature guidance  │
  └──────────────────────────┴──────────────────┴────────────┴────────────────────────────────────────┘
"""

import logging
import os
import time
from typing import Any, Dict, Optional

from vertexai import rag

from tools._rag_client import _ensure_vertex_init

logger = logging.getLogger(__name__)

# ── env var for the support/docs corpus ──────────────────────────────────────
_SUPPORT_CORPUS_ENV = "RAG_SUPPORT_CORPUS_NAME"


def _get_support_corpus() -> str:
    corpus = os.environ.get(_SUPPORT_CORPUS_ENV)
    if not corpus:
        raise KeyError(
            f"Environment variable '{_SUPPORT_CORPUS_ENV}' is not set. "
            "Add it to your .env file pointing to the support/installation corpus."
        )
    return corpus


def _run_rag_query(
    query: str,
    corpus_name: str,
    top_k: int,
    similarity_threshold: float,
    query_type: str,
) -> Dict[str, Any]:
    """Shared RAG execution — returns a normalised result dict."""
    _ensure_vertex_init()
    vector_distance_threshold = 1.0 - similarity_threshold

    logger.info(
        "Support RAG query | type=%s | corpus=%s | top_k=%d | threshold=%.2f | query='%s'",
        query_type, corpus_name, top_k, similarity_threshold, query[:120],
    )

    t0 = time.time()
    response = rag.retrieval_query(
        rag_resources=[rag.RagResource(rag_corpus=corpus_name)],
        text=query,
        rag_retrieval_config=rag.RagRetrievalConfig(
            top_k=top_k,
            filter=rag.Filter(vector_distance_threshold=vector_distance_threshold),
        ),
    )
    query_time = round(time.time() - t0, 3)

    contexts = []
    for i, ctx in enumerate(response.contexts.contexts):
        distance  = getattr(ctx, "distance", 0.0) or 0.0
        relevance = round(1.0 - distance, 4)
        contexts.append({
            "rank":                i + 1,
            "text":                ctx.text,
            "relevance_score":     relevance,
            "distance":            round(distance, 4),
            "source_uri":          getattr(ctx, "source_uri", "unknown"),
            "source_display_name": getattr(ctx, "source_display_name", "unknown"),
        })

    if not contexts:
        logger.info("Support RAG returned 0 results | query='%s'", query)
        return {
            "success":       True,
            "query":         query,
            "query_type":    query_type,
            "corpus_name":   corpus_name,
            "num_results":   0,
            "answer":        None,
            "source_chunks": [],
            "summary":       {"total_contexts": 0, "avg_relevance": 0.0, "top_relevance": 0.0},
            "query_time":    query_time,
            "message":       (
                "No relevant documentation found. Try rephrasing your question, "
                "or contact Movon support for direct assistance."
            ),
        }

    avg_relevance = round(sum(c["relevance_score"] for c in contexts) / len(contexts), 4)
    top_relevance = max(c["relevance_score"] for c in contexts)

    logger.info(
        "Support RAG done | type=%s | results=%d | top_relevance=%.4f | time=%.3fs",
        query_type, len(contexts), top_relevance, query_time,
    )

    return {
        "success":       True,
        "query":         query,
        "query_type":    query_type,
        "corpus_name":   corpus_name,
        "num_results":   len(contexts),
        "answer":        contexts[0]["text"],
        "source_chunks": contexts,
        "summary": {
            "total_contexts": len(contexts),
            "avg_relevance":  avg_relevance,
            "top_relevance":  top_relevance,
        },
        "query_time":    query_time,
        "message":       f"Found {len(contexts)} relevant documentation section(s).",
    }


# ─────────────────────────────────────────────────────────────────────────────
# Tool 1 — Installation Guide Search
# ─────────────────────────────────────────────────────────────────────────────

def query_installation_guide(
    query: str,
    product_name: Optional[str] = None,
    top_k: int = 5,
    similarity_threshold: float = 0.5,
) -> Dict[str, Any]:
    """
    Search the product installation guide corpus for setup and configuration help.

    Use this tool when the user asks about:
    - How to install, set up, or configure a Movon product
    - Hardware or software requirements
    - Step-by-step onboarding / deployment instructions
    - Wiring diagrams, device pairing, or network configuration
    - Troubleshooting installation issues (device not connecting, etc.)

    Args:
        query: Natural-language question about installation or setup
               (e.g. "How do I install the GPS tracker on my vehicle?").
        product_name: Optional product name to scope the search
                      (e.g. "Movon FleetTrack Pro", "Movon DashCam X2").
                      Narrows results to that product's documentation.
        top_k: Number of document chunks to retrieve (default 5).
        similarity_threshold: Minimum relevance score 0.0–1.0 (default 0.5).

    Returns:
        dict with:
            success         – bool
            query           – echo of input query
            query_type      – "installation_guide"
            corpus_name     – corpus queried
            num_results     – number of chunks returned
            answer          – text of top-ranked chunk (primary grounding signal)
            source_chunks   – list of {rank, text, relevance_score, distance,
                               source_uri, source_display_name}
            summary         – {total_contexts, avg_relevance, top_relevance}
            query_time      – seconds taken
            message         – human-readable status
    """
    try:
        corpus_name = _get_support_corpus()

        # Scope query to product if provided
        scoped_query = f"{product_name}: {query}" if product_name else query

        return _run_rag_query(
            query=scoped_query,
            corpus_name=corpus_name,
            top_k=top_k,
            similarity_threshold=similarity_threshold,
            query_type="installation_guide",
        )

    except KeyError as e:
        logger.error("Installation guide tool missing env var: %s", e)
        return {"success": False, "error": str(e), "query": query, "query_type": "installation_guide"}
    except Exception as e:
        logger.error("Installation guide query failed: %s", e)
        return {"success": False, "error": str(e), "query": query, "query_type": "installation_guide"}


# ─────────────────────────────────────────────────────────────────────────────
# Tool 2 — Product Guideline / Usage Search
# ─────────────────────────────────────────────────────────────────────────────

def query_product_guideline(
    query: str,
    product_name: Optional[str] = None,
    top_k: int = 5,
    similarity_threshold: float = 0.5,
) -> Dict[str, Any]:
    """
    Search the product guideline corpus for usage instructions, best practices, and FAQs.

    Use this tool when the user asks about:
    - How to USE a product feature after it is already installed
    - Dashboard navigation, reporting, alert configuration
    - Best practices for fleet management, route optimisation, driver monitoring
    - Product-specific FAQs (e.g. "How do I add a new vehicle to my account?")
    - Maintenance tips, firmware updates, or periodic checks
    - SLA policies, data retention, or account management guidelines

    Args:
        query: Natural-language question about product usage or guidelines
               (e.g. "How do I set a geofence alert for my drivers?").
        product_name: Optional product name to narrow the search scope.
        top_k: Number of document chunks to retrieve (default 5).
        similarity_threshold: Minimum relevance score 0.0–1.0 (default 0.5).

    Returns:
        dict with same structure as query_installation_guide, plus
            query_type = "product_guideline"
    """
    try:
        corpus_name = _get_support_corpus()

        scoped_query = f"{product_name}: {query}" if product_name else query

        return _run_rag_query(
            query=scoped_query,
            corpus_name=corpus_name,
            top_k=top_k,
            similarity_threshold=similarity_threshold,
            query_type="product_guideline",
        )

    except KeyError as e:
        logger.error("Product guideline tool missing env var: %s", e)
        return {"success": False, "error": str(e), "query": query, "query_type": "product_guideline"}
    except Exception as e:
        logger.error("Product guideline query failed: %s", e)
        return {"success": False, "error": str(e), "query": query, "query_type": "product_guideline"}
