"""PDF 解析器：按页提取文本；扫描件显式拒绝，不做 OCR。"""

from pathlib import Path

from enterprise_knowledge_agent.knowledge.exceptions import (
    DocumentParseError,
    ScannedPdfError,
)
from enterprise_knowledge_agent.knowledge.parsing.base import ParsedDocument, ParsedSection


class PdfParser:
    """使用 pypdf 提取文本层，每个非空页作为一个 section。"""

    name = "pypdf"

    def parse(self, path: Path, original_filename: str) -> ParsedDocument:
        try:
            from pypdf import PdfReader
            from pypdf.errors import PdfReadError
        except ImportError as exc:  # pragma: no cover - 依赖已在 pyproject 声明
            raise DocumentParseError(original_filename, "缺少 pypdf 依赖") from exc

        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted and reader.decrypt("") == 0:
                raise DocumentParseError(original_filename, "PDF 已加密，无法读取")
        except DocumentParseError:
            raise
        except (PdfReadError, OSError, ValueError) as exc:
            raise DocumentParseError(original_filename, f"无法打开 PDF：{exc}") from exc

        sections: list[ParsedSection] = []
        blank_pages: list[int] = []
        for page_number, page in enumerate(reader.pages, start=1):
            try:
                text = (page.extract_text() or "").strip()
            except Exception as exc:  # pypdf 对损坏页面可能抛多种异常
                raise DocumentParseError(
                    original_filename, f"第 {page_number} 页文本提取失败：{exc}"
                ) from exc
            if text:
                sections.append(ParsedSection(text=text, page_number=page_number))
            else:
                blank_pages.append(page_number)

        if not sections:
            raise ScannedPdfError(original_filename)

        warnings: list[str] = []
        if blank_pages:
            warnings.append(
                f"第 {', '.join(str(page) for page in blank_pages)} 页没有可提取文本，"
                "可能为扫描页；本系统不支持 OCR"
            )
        return ParsedDocument(sections=sections, parser_name=self.name, warnings=warnings)
