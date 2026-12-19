"""
Extracts plain text from uploaded project documents so their content can
be fed into the per-project memory store (project_memories, see
src/memory/project_memory.py) and become part of what agents recall.

Deliberately simple: no OCR, no layout/table reconstruction, no chunking
strategy beyond a flat character cap. Matches the "keyword/tag search, no
embeddings" scope decided for the memory layer - a full semantic ingestion
pipeline isn't in scope here.
"""
from io import BytesIO
import re
import zipfile

from pypdf import PdfReader
from docx import Document as DocxDocument

from src.utils.logger import get_logger

logger = get_logger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}
SUPPORTED_CONTENT_TYPES = {
    ".pdf": {"application/pdf"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    },
    ".txt": {"text/plain"},
    ".md": {"text/markdown", "text/plain"},
}

# Caps how much extracted text lands in one project_memories row. Not a
# real chunking strategy (a very long document is simply truncated, not
# split into multiple searchable entries) - good enough for the
# keyword-search scope decided for this stage; revisit if long documents
# turn out to need their later sections to actually be findable.
MAX_EXTRACTED_CHARS = 20_000


class UnsupportedFileType(Exception):
    pass


def sanitize_upload_filename(filename: str | None) -> str:
    """Keep only a safe, single filename component while preserving Unicode."""
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip().strip(".")
    if not name or name in {".", ".."}:
        raise UnsupportedFileType("A valid filename is required.")
    if len(name) > 255:
        stem, dot, extension = name.rpartition(".")
        suffix = f".{extension}" if dot else ""
        name = f"{(stem if dot else name)[:255 - len(suffix)]}{suffix}"
    return name


def validate_upload(filename: str | None, content_type: str | None, content: bytes) -> tuple[str, str]:
    """Validate filename extension, declared MIME type, and file signature."""
    safe_filename = sanitize_upload_filename(filename)
    extension = "." + safe_filename.rsplit(".", 1)[-1].lower() if "." in safe_filename else ""
    allowed_types = SUPPORTED_CONTENT_TYPES.get(extension)
    if not allowed_types:
        raise UnsupportedFileType(
            f"Unsupported file type '{extension or safe_filename}'. "
            f"Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    declared_type = (content_type or "").split(";", 1)[0].strip().lower()
    if declared_type not in allowed_types:
        raise UnsupportedFileType(
            f"File type does not match the {extension} extension."
        )

    if extension == ".pdf":
        valid_signature = content.startswith(b"%PDF-")
    elif extension == ".docx":
        try:
            with zipfile.ZipFile(BytesIO(content)) as archive:
                valid_signature = (
                    content.startswith(b"PK\x03\x04")
                    and "word/document.xml" in archive.namelist()
                )
        except (OSError, zipfile.BadZipFile):
            valid_signature = False
    else:
        try:
            content.decode("utf-8-sig")
            valid_signature = b"\x00" not in content
        except UnicodeDecodeError:
            valid_signature = False
    if not valid_signature:
        raise UnsupportedFileType(
            f"File contents do not match the declared {extension} file type."
        )
    return safe_filename, declared_type


def extract_text(filename: str, content: bytes) -> str:
    """Returns extracted text (possibly empty, e.g. for a scanned/image-only
    PDF with no text layer - that's a valid, expected outcome, not an
    error). Raises UnsupportedFileType for anything outside
    SUPPORTED_EXTENSIONS - callers turn that into a 415."""
    safe_filename = sanitize_upload_filename(filename)
    ext = "." + safe_filename.rsplit(".", 1)[-1].lower() if "." in safe_filename else ""
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFileType(
            f"Unsupported file type '{ext or safe_filename}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    try:
        if ext == ".pdf":
            text = _extract_pdf(content)
        elif ext == ".docx":
            text = _extract_docx(content)
        else:  # .txt, .md
            text = content.decode("utf-8", errors="replace")
    except Exception as e:
        # A corrupt/malformed file shouldn't crash the upload - it should
        # come back as "uploaded, but nothing extracted", same as a
        # scanned PDF with no text layer. The file itself is still saved.
        logger.warning("Text extraction failed, continuing with empty text", filename=filename, error=str(e))
        return ""

    return text[:MAX_EXTRACTED_CHARS]


def _extract_pdf(content: bytes) -> str:
    reader = PdfReader(BytesIO(content))
    pages = []
    for page in reader.pages:
        page_text = page.extract_text()
        if page_text:
            pages.append(page_text)
    return "\n\n".join(pages)


def _extract_docx(content: bytes) -> str:
    doc = DocxDocument(BytesIO(content))
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            row_text = " | ".join(cell.text.strip() for cell in row.cells)
            if row_text.strip(" |"):
                paragraphs.append(row_text)
    return "\n".join(paragraphs)
