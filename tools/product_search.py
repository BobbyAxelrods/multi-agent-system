"""
Product search tools — SALES AGENT USE ONLY (public, no auth required).

Exposes a single tool:
    query_product_rag   — query the ingested product corpus for grounded answers

Admin corpus management (import, delete, list, stats) lives in tools/admin_corpus.py
and requires authentication.

  ┌───────────────────────┬────────────────────┬─────────────┬────────────────────────────────────┐
  │         Tool          │       Agent        │    Auth     │               Reason               │
  │                       │                    │  required   │                                    │
  ├───────────────────────┼────────────────────┼─────────────┼────────────────────────────────────┤
  │ query_product_rag     │ product_info_agent │ No          │ Customers ask product questions    │
  │                       │                    │             │ unauthenticated                    │
  ├───────────────────────┼────────────────────┼─────────────┼────────────────────────────────────┤
  │ list_corpus_files     │ admin_agent        │ Yes         │ Corpus metadata is internal        │
  ├───────────────────────┼────────────────────┼─────────────┼────────────────────────────────────┤
  │ get_corpus_stats      │ admin_agent        │ Yes         │ Internal operational data          │
  ├───────────────────────┼────────────────────┼─────────────┼────────────────────────────────────┤
  │ import_file_to_corpus │ admin_agent        │ Yes         │ Mutates the knowledge base         │
  ├───────────────────────┼────────────────────┼─────────────┼────────────────────────────────────┤
  │ delete_corpus_file    │ admin_agent        │ Yes         │ Destructive operation              │

  
Reference: https://github.com/Sjhaank/adk-vertex-ai-rag_v2/blob/main/rag/tools/corpus_tools.py
"""

import logging
import os
import time
from typing import Dict, Any

from vertexai import rag

from tools._rag_client import _ensure_vertex_init

logger = logging.getLogger(__name__)


def query_product_rag(
    query: str,
    top_k: int = 5,
    similarity_threshold: float = 0.5,
) -> Dict[str, Any]:
    """
    Query the Vertex AI RAG Engine corpus for accurate product information.

    Use this tool for any question about product features, pricing, specs,
    integrations, FAQs, or plan comparisons. It retrieves grounded answers
    directly from the official product documentation corpus.

    Args:
        query: Natural-language question about the product
               (e.g. "What integrations does the Growth plan support?").
        top_k: Number of top document chunks to retrieve (default 5).
        similarity_threshold: Minimum relevance score 0.0–1.0 (default 0.5).
                              Chunks below this score are excluded.

    Returns:
        dict with:
            success         – bool
            query           – echo of the input query
            corpus_name     – corpus that was queried
            num_results     – number of chunks returned
            answer          – text of the top-ranked chunk (LLM grounding signal)
            source_chunks   – list of {rank, text, relevance_score, distance,
                               source_uri, source_display_name}
            summary         – {total_contexts, avg_relevance, top_relevance}
            query_time      – seconds taken
            message         – human-readable status
    """
    try:
        _ensure_vertex_init()

        corpus_name = os.environ["RAG_CORPUS_NAME"]  # full resource path required
        # cosine space: distance = 1 - similarity
        vector_distance_threshold = 1.0 - similarity_threshold

        logger.info(
            "RAG query | corpus=%s | top_k=%d | threshold=%.2f | query='%s'",
            corpus_name, top_k, similarity_threshold, query[:120],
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
            logger.info("RAG query returned 0 results | query='%s'", query)
            return {
                "success":       True,
                "query":         query,
                "corpus_name":   corpus_name,
                "num_results":   0,
                "answer":        None,
                "source_chunks": [],
                "summary":       {"total_contexts": 0, "avg_relevance": 0, "top_relevance": 0},
                "query_time":    query_time,
                "message":       "No relevant product information found. Try rephrasing or broadening the question.",
            }

        avg_relevance = round(sum(c["relevance_score"] for c in contexts) / len(contexts), 4)
        top_relevance = max(c["relevance_score"] for c in contexts)

        logger.info(
            "RAG query done | results=%d | top_relevance=%.4f | time=%.3fs",
            len(contexts), top_relevance, query_time,
        )

        return {
            "success":       True,
            "query":         query,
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
            "message":       f"Found {len(contexts)} relevant context(s).",
        }

    except KeyError as e:
        logger.error("RAG tool missing env var: %s", e)
        return {
            "success": False,
            "error":   f"Missing configuration: {e}. Set RAG_CORPUS_NAME and GOOGLE_CLOUD_PROJECT.",
            "query":   query,
        }
    except Exception as e:
        logger.error("RAG query failed: %s", e)
        return {"success": False, "error": str(e), "query": query}
