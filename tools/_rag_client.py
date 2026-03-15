"""
Internal shared RAG client — not exposed as agent tools.

Provides:
  - _ensure_vertex_init()  : lazy singleton Vertex AI initialisation
  - ChunkingStrategy       : adaptive chunk size per file type / file size
"""

import logging
import os
from typing import Dict

import vertexai

logger = logging.getLogger(__name__)

_vertex_initialized = False


def _ensure_vertex_init() -> None:
    """Initialise Vertex AI once per process."""
    global _vertex_initialized
    if not _vertex_initialized:
        project = os.environ["GOOGLE_CLOUD_PROJECT"]
        location = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
        vertexai.init(project=project, location=location)
        _vertex_initialized = True
        logger.debug("Vertex AI initialised | project=%s location=%s", project, location)


class ChunkingStrategy:
    """Adaptive chunking config based on file type and size."""

    _STRATEGIES: Dict[str, Dict[str, int]] = {
        ".txt":  {"chunk_size": 1024, "chunk_overlap": 100},
        ".pdf":  {"chunk_size": 1500, "chunk_overlap": 150},
        ".docx": {"chunk_size": 1200, "chunk_overlap": 120},
        ".xlsx": {"chunk_size":  800, "chunk_overlap":  80},
        ".csv":  {"chunk_size":  600, "chunk_overlap":  60},
        ".json": {"chunk_size": 1000, "chunk_overlap": 100},
        ".html": {"chunk_size": 1200, "chunk_overlap": 120},
        ".md":   {"chunk_size": 1100, "chunk_overlap": 110},
        ".pptx": {"chunk_size":  900, "chunk_overlap":  90},
    }

    @staticmethod
    def get_optimal_chunk_size(file_type: str, file_size: int = 0) -> Dict[str, int]:
        """Return chunk_size and chunk_overlap tuned for the given file type/size."""
        config = dict(
            ChunkingStrategy._STRATEGIES.get(
                file_type.lower(),
                ChunkingStrategy._STRATEGIES[".txt"],
            )
        )
        if file_size > 5 * 1024 * 1024:        # > 5 MB → bigger chunks
            config["chunk_size"]    = int(min(config["chunk_size"]    * 1.5, 2048))
            config["chunk_overlap"] = int(min(config["chunk_overlap"] * 1.5,  200))
        elif file_size < 100 * 1024:            # < 100 KB → smaller chunks
            config["chunk_size"]    = int(max(config["chunk_size"]    * 0.7,  512))
            config["chunk_overlap"] = int(max(config["chunk_overlap"] * 0.7,   50))
        return config
