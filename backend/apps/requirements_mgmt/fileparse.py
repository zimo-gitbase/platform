"""需求文档文件解析：txt/md 直读，docx 用标准库解 XML，pdf 用 pypdf（缺了自动补齐安装）。"""
from __future__ import annotations
import io, re, zipfile

def extract_docx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
    paragraphs = []
    for para in re.findall(r"<w:p[ >].*?</w:p>", xml, flags=re.S):
        texts = re.findall(r"<w:t[^>]*>([^<]*)</w:t>", para)
        if texts:
            paragraphs.append("".join(texts))
    return "\n".join(paragraphs)

def extract_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        from apps.executions.provision import _run
        import sys
        ok, _out = _run([sys.executable, "-m", "pip", "install", "pypdf"], timeout=300)
        if not ok:
            raise RuntimeError("pypdf 自动安装失败，请点「自动补齐环境」后重试")
        from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages)

def extract_text(filename: str, data: bytes) -> str:
    name = (filename or "").lower()
    if name.endswith(".docx"):
        return extract_docx(data)
    if name.endswith(".pdf"):
        return extract_pdf(data)
    return data.decode("utf-8", errors="ignore")
