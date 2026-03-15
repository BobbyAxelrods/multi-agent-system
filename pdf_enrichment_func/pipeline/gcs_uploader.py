"""
Google Cloud Storage uploader.

Handles:
  - Uploading the enriched PDF to GCS
  - Setting correct content type
  - Returning the gs:// URI for Vertex AI RAG corpus ingestion

Authentication:
  Reads GOOGLE_APPLICATION_CREDENTIALS_JSON env var (full JSON string of service
  account key) and writes it to /tmp/sa_key.json on first call. Falls back to
  Application Default Credentials (ADC) if the env var is not set.
"""

import json
import logging
import os
import tempfile
from typing import Optional

from google.cloud import storage
from google.oauth2 import service_account

logger = logging.getLogger(__name__)

_gcs_client: Optional[storage.Client] = None


def _get_client() -> storage.Client:
    """Lazily initialise the GCS client, handling service account JSON from env."""
    global _gcs_client
    if _gcs_client is not None:
        return _gcs_client

    sa_json = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS_JSON", "").strip()

    if sa_json:
        # Write JSON key to /tmp so google-auth can read it
        key_path = os.path.join(tempfile.gettempdir(), "gcp_sa_key.json")
        if not os.path.exists(key_path):
            with open(key_path, "w") as f:
                f.write(sa_json)
            logger.debug("Wrote GCP service account key to %s", key_path)
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = key_path

    project = os.environ.get("GOOGLE_CLOUD_PROJECT")
    _gcs_client = storage.Client(project=project)
    logger.debug("GCS client initialised | project=%s", project)
    return _gcs_client


def upload_to_gcs(
    local_path: str,
    bucket_name: str,
    destination_blob: str,
    content_type: str = "application/pdf",
) -> str:
    """
    Upload a local file to a GCS bucket.

    Args:
        local_path:       Absolute path to the local file (e.g. /tmp/doc_enriched.pdf).
        bucket_name:      GCS bucket name (without gs:// prefix).
        destination_blob: Blob path within the bucket (e.g. "enriched/123/doc.pdf").
        content_type:     MIME type to set on the blob (default: application/pdf).

    Returns:
        gs:// URI of the uploaded blob (e.g. gs://my-bucket/enriched/123/doc.pdf).

    Raises:
        google.cloud.exceptions.GoogleCloudError: On upload failure.
    """
    client = _get_client()
    bucket = client.bucket(bucket_name)
    blob = bucket.blob(destination_blob)

    blob.upload_from_filename(local_path, content_type=content_type)

    gcs_uri = f"gs://{bucket_name}/{destination_blob}"
    logger.info(
        "Uploaded to GCS | uri=%s | size=%d bytes",
        gcs_uri,
        os.path.getsize(local_path),
    )
    return gcs_uri
