"""
Admin corpus management tools — ADMIN AGENT USE ONLY (requires authentication).

These tools allow authorised admins to manage the product RAG corpus:
    list_corpus_files       — see all ingested documents
    get_corpus_stats        — storage and file-type breakdown
    import_file_to_corpus   — ingest a new GCS file into the corpus
    delete_corpus_file      — remove a specific file from the corpus

Authentication is enforced at the agent level via AuthStatusCheckPlugin.
The admin_agent must NOT appear in UNAUTH_ACCESS_ALLOW_LIST.

Sales agents (product_info_agent etc.) must NOT import from this module.
They use tools/product_search.py instead.

Reference: https://github.com/Sjhaank/adk-vertex-ai-rag_v2/blob/main/rag/tools/corpus_tools.py
"""

import logging
import os
import time
from pathlib import Path
from typing import Dict, Any, Optional

from vertexai import rag

from tools._rag_client import _ensure_vertex_init, ChunkingStrategy

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# READ — corpus inspection
# ---------------------------------------------------------------------------

def list_corpus_files(max_results: int = 100) -> Dict[str, Any]:
    """
    List all files currently ingested in the product RAG corpus.

    Use this to audit what product documents the sales agent can retrieve.

    Args:
        max_results: Maximum number of files to return (default 100).

    Returns:
        dict with file_count, total_size_mb, and files list
        (name, display_name, gcs_uri, size_mb, create_time).
    """
    try:
        _ensure_vertex_init()
        corpus_name = os.environ["RAG_CORPUS_NAME"]

        files = list(rag.list_files(corpus_name=corpus_name) or [])

        files_info = []
        total_size = 0
        for f in files[:max_results]:
            size_bytes = getattr(f, "size_bytes", 0) or 0
            total_size += size_bytes
            files_info.append({
                "name":         f.name,
                "display_name": getattr(f, "display_name", ""),
                "gcs_uri":      getattr(f, "gcs_uri", ""),
                "size_mb":      round(size_bytes / (1024 * 1024), 3),
                "create_time":  str(getattr(f, "create_time", "")),
            })

        logger.info("list_corpus_files | corpus=%s | count=%d", corpus_name, len(files_info))
        return {
            "success":       True,
            "corpus_name":   corpus_name,
            "file_count":    len(files_info),
            "total_size_mb": round(total_size / (1024 * 1024), 2),
            "files":         files_info,
            "message":       f"Found {len(files_info)} file(s) in corpus.",
        }

    except Exception as e:
        logger.error("list_corpus_files failed: %s", e)
        return {"success": False, "error": str(e)}


def get_corpus_stats() -> Dict[str, Any]:
    """
    Return high-level statistics for the product RAG corpus.

    Shows total files, storage used, and a breakdown by file type.
    Useful for knowing when the corpus needs updating or cleanup.

    Returns:
        dict with file_count, total_size_mb, file_types breakdown.
    """
    try:
        _ensure_vertex_init()
        corpus_name = os.environ["RAG_CORPUS_NAME"]

        files = list(rag.list_files(corpus_name=corpus_name) or [])

        file_types: Dict[str, int] = {}
        total_size = 0
        for f in files:
            uri = getattr(f, "gcs_uri", "") or getattr(f, "name", "")
            ext = Path(uri).suffix.lower() or "unknown"
            file_types[ext] = file_types.get(ext, 0) + 1
            total_size += getattr(f, "size_bytes", 0) or 0

        total_mb = round(total_size / (1024 * 1024), 2)
        logger.info("get_corpus_stats | corpus=%s | files=%d | size_mb=%.2f", corpus_name, len(files), total_mb)
        return {
            "success":       True,
            "corpus_name":   corpus_name,
            "file_count":    len(files),
            "total_size_mb": total_mb,
            "file_types":    file_types,
            "message":       f"Corpus has {len(files)} file(s) totalling {total_mb} MB.",
        }

    except Exception as e:
        logger.error("get_corpus_stats failed: %s", e)
        return {"success": False, "error": str(e)}


# ---------------------------------------------------------------------------
# WRITE — corpus mutation (admin only)
# ---------------------------------------------------------------------------

def import_file_to_corpus(
    gcs_uri: str,
    chunk_size: Optional[int] = None,
    chunk_overlap: Optional[int] = None,
    use_smart_chunking: bool = True,
) -> Dict[str, Any]:
    """
    Import a product document from GCS into the RAG corpus.

    The file must already be uploaded to GCS before calling this tool.
    Use smart chunking (default on) to automatically pick the best chunk
    size for the file type.

    Args:
        gcs_uri: GCS URI of the file, e.g. gs://my-bucket/docs/product_guide.pdf
        chunk_size: Override chunk size in tokens (optional).
        chunk_overlap: Override overlap in tokens (optional).
        use_smart_chunking: Auto-select chunk config from file type (default True).

    Returns:
        dict with success, imported_files count, chunking_config used.
    """
    try:
        _ensure_vertex_init()
        corpus_name = os.environ["RAG_CORPUS_NAME"]

        # Resolve chunk config
        if chunk_size and chunk_overlap:
            chunk_cfg = {"chunk_size": chunk_size, "chunk_overlap": chunk_overlap}
        elif use_smart_chunking:
            file_ext = Path(gcs_uri.split("/")[-1]).suffix
            chunk_cfg = ChunkingStrategy.get_optimal_chunk_size(file_ext)
        else:
            chunk_cfg = {"chunk_size": 1024, "chunk_overlap": 100}

        logger.info(
            "import_file_to_corpus | corpus=%s | uri=%s | chunk_cfg=%s",
            corpus_name, gcs_uri, chunk_cfg,
        )

        t0 = time.time()
        response = rag.import_files(
            corpus_name=corpus_name,
            paths=[gcs_uri],
            transformation_config=rag.TransformationConfig(
                chunking_config=rag.ChunkingConfig(
                    chunk_size=chunk_cfg["chunk_size"],
                    chunk_overlap=chunk_cfg["chunk_overlap"],
                )
            ),
        )
        elapsed = round(time.time() - t0, 2)

        imported = getattr(response, "imported_rag_files_count", 0)
        skipped  = getattr(response, "skipped_rag_files_count", 0)

        logger.info("import_file_to_corpus done | imported=%d | skipped=%d | time=%.2fs", imported, skipped, elapsed)
        return {
            "success":        True,
            "corpus_name":    corpus_name,
            "gcs_uri":        gcs_uri,
            "imported_files": imported,
            "skipped_files":  skipped,
            "chunking_config": chunk_cfg,
            "import_time":    elapsed,
            "message":        f"Successfully imported {imported} file(s) into corpus.",
        }

    except KeyError as e:
        logger.error("import_file_to_corpus missing env var: %s", e)
        return {"success": False, "error": f"Missing configuration: {e}."}
    except Exception as e:
        logger.error("import_file_to_corpus failed: %s", e)
        return {"success": False, "error": str(e), "gcs_uri": gcs_uri}


def delete_corpus_file(file_name: str) -> Dict[str, Any]:
    """
    Remove a specific file from the RAG corpus by its resource name.

    Use list_corpus_files first to get the exact file name (resource path).
    This permanently removes the file's chunks from the vector index.

    Args:
        file_name: Full resource name of the file, e.g.
                   projects/my-proj/locations/us-central1/ragCorpora/123/ragFiles/456

    Returns:
        dict with success and confirmation message.
    """
    try:
        _ensure_vertex_init()

        logger.info("delete_corpus_file | file=%s", file_name)
        rag.delete_file(name=file_name)

        logger.info("delete_corpus_file done | file=%s", file_name)
        return {
            "success":   True,
            "file_name": file_name,
            "message":   f"File '{file_name}' successfully deleted from corpus.",
        }

    except Exception as e:
        logger.error("delete_corpus_file failed: %s", e)
        return {"success": False, "error": str(e), "file_name": file_name}
