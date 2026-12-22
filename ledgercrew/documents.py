"""Gets the text out of an uploaded file."""

import io

MAX_BYTES = 2_000_000
MAX_PAGES = 10
MAX_CHARACTERS = 30_000


class Unreadable(ValueError):
    pass


def read_file(name: str, data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise Unreadable("The file is larger than 2 MB.")
    if data.startswith(b"%PDF"):
        text = read_pdf(data)
    elif name.lower().endswith(".txt"):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise Unreadable("The text file is not saved as UTF-8.") from None
    else:
        raise Unreadable("Upload a PDF or a .txt file.")
    text = text.replace("\r\n", "\n").replace("\x00", "")
    if not text.strip():
        raise Unreadable("No text was found. Scanned PDFs are not supported yet.")
    if len(text) > MAX_CHARACTERS:
        raise Unreadable("The document is too long for one invoice.")
    return text


def read_pdf(data: bytes) -> str:
    from pypdf import PdfReader

    try:
        pages = PdfReader(io.BytesIO(data)).pages
        if len(pages) > MAX_PAGES:
            raise Unreadable(f"The PDF has more than {MAX_PAGES} pages.")
        return "\n".join(page.extract_text() for page in pages)
    except Unreadable:
        raise
    except Exception:
        raise Unreadable("The PDF could not be opened. It may be damaged or locked.") from None
