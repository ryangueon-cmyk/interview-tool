from __future__ import annotations

import io
import os
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload

SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
]


def _build_service(impersonate: str) -> Any:
    sa_file = os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"]
    creds = service_account.Credentials.from_service_account_file(
        sa_file, scopes=SCOPES
    ).with_subject(impersonate)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def list_files_in_folder(folder_id: str) -> list[dict]:
    """Return [{id, name, mimeType}] for all files in a Drive folder."""
    delegated = os.environ["GOOGLE_DELEGATED_ACCOUNT"]
    service = _build_service(delegated)
    results = service.files().list(
        q=f"'{folder_id}' in parents and trashed = false",
        fields="files(id, name, mimeType)",
        pageSize=100,
    ).execute()
    return results.get("files", [])


def read_file_text(file_id: str, mime_type: str | None = None) -> str:
    """
    Download file content as plain text.
    Google Docs are exported as text/plain; other files are downloaded directly.
    """
    delegated = os.environ["GOOGLE_DELEGATED_ACCOUNT"]
    service = _build_service(delegated)

    if mime_type is None:
        meta = service.files().get(fileId=file_id, fields="mimeType").execute()
        mime_type = meta["mimeType"]

    buf = io.BytesIO()
    if mime_type == "application/vnd.google-apps.document":
        request = service.files().export_media(fileId=file_id, mimeType="text/plain")
    else:
        request = service.files().get_media(fileId=file_id)

    downloader = MediaIoBaseDownload(buf, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()

    return buf.getvalue().decode("utf-8", errors="replace")


def upload_file(local_path: str, folder_id: str, filename: str | None = None) -> str:
    """Upload a local file to Drive. Returns the file ID."""
    delegated = os.environ["GOOGLE_DELEGATED_ACCOUNT"]
    service = _build_service(delegated)
    name = filename or os.path.basename(local_path)
    file_metadata = {"name": name, "parents": [folder_id]}
    media = MediaFileUpload(local_path, resumable=True)
    created = service.files().create(
        body=file_metadata, media_body=media, fields="id"
    ).execute()
    return created["id"]


def create_doc(
    title: str,
    body_text: str,
    folder_id: str,
    dry_run: bool = False,
) -> str:
    """
    Create a Google Doc with the given title and plain-text body.
    Returns the doc URL (or a dry-run placeholder).
    """
    if dry_run:
        return f"(dry-run) Would create doc: {title}"

    delegated = os.environ["GOOGLE_DELEGATED_ACCOUNT"]
    drive_service = _build_service(delegated)

    # Create Docs API service
    sa_file = os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"]
    creds = service_account.Credentials.from_service_account_file(
        sa_file,
        scopes=["https://www.googleapis.com/auth/documents", "https://www.googleapis.com/auth/drive.file"],
    ).with_subject(delegated)
    docs_service = build("docs", "v1", credentials=creds, cache_discovery=False)

    doc = docs_service.documents().create(body={"title": title}).execute()
    doc_id = doc["documentId"]

    # Write body content
    docs_service.documents().batchUpdate(
        documentId=doc_id,
        body={
            "requests": [
                {
                    "insertText": {
                        "location": {"index": 1},
                        "text": body_text,
                    }
                }
            ]
        },
    ).execute()

    # Move to target folder
    drive_service.files().update(
        fileId=doc_id,
        addParents=folder_id,
        removeParents="root",
        fields="id, parents",
    ).execute()

    return f"https://docs.google.com/document/d/{doc_id}/edit"


def find_file_by_name(folder_id: str, name_fragment: str) -> dict | None:
    """Return first file in folder whose name contains name_fragment (case-insensitive)."""
    files = list_files_in_folder(folder_id)
    fragment = name_fragment.lower()
    for f in files:
        if fragment in f["name"].lower():
            return f
    return None
