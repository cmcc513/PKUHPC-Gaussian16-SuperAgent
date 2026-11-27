"""User attachments: ingest text/images/PDF, extract text, page through it.

Attachments live under ``<project>/attachments`` so a project stays portable.  Text
and PDF content is extracted once at ingest time and stored in the database; images
are passed to vision-capable models as base64 data URIs by the engine.
"""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..domain.models import ChatAttachment, new_id, utcnow

if TYPE_CHECKING:  # pragma: no cover - import cycle guard
    from ..storage.project_store import ProjectStore

TEXT_SUFFIXES = {
    ".txt",
    ".md",
    ".markdown",
    ".rst",
    ".csv",
    ".tsv",
    ".dat",
    ".log",
    ".out",
    ".err",
    ".gjf",
    ".com",
    ".inp",
    ".xyz",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".sh",
    ".py",
    ".tex",
    ".bib",
}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
PDF_SUFFIXES = {".pdf"}
ALL_SUFFIXES = TEXT_SUFFIXES | IMAGE_SUFFIXES | PDF_SUFFIXES

IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}

MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TEXT_CHARS = 400_000
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGES_PER_MESSAGE = 4

DIALOG_FILTER = (
    "支持的附件 (*.txt *.md *.csv *.log *.out *.err *.gjf *.com *.inp *.xyz *.json "
    "*.yaml *.yml *.py *.sh *.tex *.bib *.png *.jpg *.jpeg *.webp *.gif *.bmp *.pdf);;"
    "文本 (*.txt *.md *.csv *.log *.out *.err *.gjf *.com *.inp *.xyz *.json *.yaml *.yml *.py *.sh *.tex *.bib);;"
    "图片 (*.png *.jpg *.jpeg *.webp *.gif *.bmp *.tif *.tiff);;"
    "PDF (*.pdf);;"
    "所有文件 (*)"
)


class AttachmentError(Exception):
    """Raised when a file cannot be attached (too large, unreadable, bad type)."""


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^\w.\- ()\u4e00-\u9fff]+", "_", name).strip(" .")
    return cleaned[:120] or "attachment"


def classify(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in PDF_SUFFIXES:
        return "pdf"
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix in TEXT_SUFFIXES:
        return "text"
    return ""


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8", "utf-16", "gb18030", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def extract_pdf(data: bytes) -> tuple[str, int, str]:
    """Return (text, page_count, note).  Falls back to a readable note without pypdf."""
    try:  # pragma: no cover - depends on the optional install
        from pypdf import PdfReader
    except ImportError:
        return (
            "",
            0,
            "未安装 pypdf，无法提取 PDF 正文；请把需要的段落复制到对话里，或安装 pypdf 后重新上传。",
        )
    import io

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = len(reader.pages)
        chunks: list[str] = []
        for index, page in enumerate(reader.pages, 1):
            try:
                text = page.extract_text() or ""
            except Exception:  # noqa: BLE001 - one broken page must not lose the rest
                text = ""
            if text.strip():
                chunks.append(f"--- 第 {index} 页 ---\n{text.strip()}")
        body = "\n\n".join(chunks)
    except Exception as exc:  # noqa: BLE001 - corrupt or encrypted PDF
        return "", 0, f"PDF 解析失败：{exc}"
    if not body.strip():
        return "", pages, "PDF 没有可提取的文本（可能是扫描件或纯图片）；请提供文本或整页截图。"
    note = f"已提取 {pages} 页中的文本" if pages else "已提取文本"
    return body[:MAX_TEXT_CHARS], pages, note


def _write_file(store: "ProjectStore", attachment_id: str, name: str, data: bytes) -> str:
    folder = store.root / "attachments"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{attachment_id}__{_safe_name(name)}"
    path.write_bytes(data)
    return store.relpath(path)


def ingest(store: "ProjectStore", conversation_id: str, source: str | Path) -> ChatAttachment:
    """Copy a user file into the project and record it as a chat attachment."""
    path = Path(source)
    if not path.is_file():
        raise AttachmentError(f"找不到文件：{path}")
    kind = classify(path)
    if not kind:
        raise AttachmentError(
            f"不支持的文件类型：{path.suffix or '（无扩展名）'}；支持文本、图片和 PDF。"
        )
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise AttachmentError(
            f"文件过大（{size / 1024 / 1024:.1f} MB），单个附件上限 {MAX_FILE_BYTES // 1024 // 1024} MB。"
        )
    data = path.read_bytes()
    attachment_id = new_id("att")
    relpath = _write_file(store, attachment_id, path.name, data)
    mime = IMAGE_MIME.get(path.suffix.lower(), "application/pdf" if kind == "pdf" else "text/plain")
    pages = 0
    char_count = 0
    note = ""
    if kind == "text":
        text = _decode_text(data)
        char_count = len(text)
        note = f"共 {len(text.splitlines())} 行" if text else "空文件"
    elif kind == "pdf":
        text, pages, note = extract_pdf(data)
        char_count = len(text)
    else:
        note = f"图片 {size / 1024:.0f} KB"
    attachment = ChatAttachment(
        id=attachment_id,
        conversation_id=conversation_id,
        name=path.name,
        kind=kind,
        mime=mime,
        size=size,
        relpath=relpath,
        sha256=hashlib.sha256(data).hexdigest(),
        pages=pages,
        char_count=char_count,
        note=note,
        created_at=utcnow(),
    )
    store.add_attachment(attachment)
    store.log_event("user", "attachment.add", "attachment", attachment.id, "ok", {"name": path.name})
    return attachment


def text_body(store: "ProjectStore", attachment: ChatAttachment) -> str:
    """Full extracted text (text or PDF); empty for images and unreadable PDFs."""
    if attachment.kind == "text":
        return _decode_text(store.abspath(attachment.relpath).read_bytes())[:MAX_TEXT_CHARS]
    if attachment.kind == "pdf":
        text, _pages, _note = extract_pdf(store.abspath(attachment.relpath).read_bytes())
        return text
    return ""


def page_text(
    store: "ProjectStore", attachment: ChatAttachment, start_line: int = 1, max_lines: int = 200
) -> tuple[str, int, int]:
    """Page through extracted text: returns (numbered lines, last line, total lines)."""
    body = text_body(store, attachment)
    lines = body.splitlines()
    total = len(lines)
    start = max(1, int(start_line))
    limit = max(1, min(500, int(max_lines)))
    chunk = lines[start - 1 : start - 1 + limit]
    numbered = "\n".join(f"{start + offset}: {line}" for offset, line in enumerate(chunk))
    return numbered, start + len(chunk) - 1, total


def image_payload(store: "ProjectStore", attachment: ChatAttachment) -> tuple[str, str] | None:
    """Return (mime, base64) for a vision model, or None when the image is unusable."""
    if attachment.kind != "image" or attachment.size > MAX_IMAGE_BYTES:
        return None
    data = store.abspath(attachment.relpath).read_bytes()
    return attachment.mime, base64.b64encode(data).decode("ascii")


def as_dict(attachment: ChatAttachment) -> dict[str, Any]:
    return {
        "id": attachment.id,
        "name": attachment.name,
        "kind": attachment.kind,
        "mime": attachment.mime,
        "size": attachment.size,
        "pages": attachment.pages,
        "char_count": attachment.char_count,
        "note": attachment.note,
        "message_id": attachment.message_id,
    }
