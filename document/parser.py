"""Parse supported formats into ordered blocks without inventing page locations."""

import hashlib
import io
import re
from pathlib import Path
from urllib.parse import unquote
from zipfile import BadZipFile

import pymupdf
from docx import Document
from docx.oxml.ns import qn
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import etree
from markdown_it import MarkdownIt

from schemas.document import DocumentBlock, DocumentSource, ParsedDocument, PdfBookmark, TableCell, TableData

CAPTION = re.compile(r"^\s*((?:图|表|Figure\s*|Table\s*|Fig\.\s*)\s*\d+(?:[.．\-–]\d+)*)", re.I)
LABEL = re.compile(r"(?:图|表|Figure\s*|Table\s*|Fig\.\s*)\s*\d+(?:[.．\-–]\d+)*", re.I)
CHAPTER = re.compile(r"^第[一二三四五六七八九十百\d]+[章节篇部]\s*\S")
NUMBERED_HEADING = re.compile(r"^(\d+(?:\.\d+)*)(?:\s+|[、．])\S")
SECTION_REFERENCE = re.compile(r"(?:见|参照|参考)\s*(?:第\s*)?(\d+(?:\.\d+)+)")
MARKER = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")


def _label(text: str) -> str:
    text = text.lower().replace("figure", "图").replace("fig.", "图").replace("table", "表")
    return re.sub(r"\s+", "", text).replace("．", ".").replace("–", "-")


class _Builder:
    def __init__(self, path: Path, data: bytes, format_: str):
        self.name = path.name
        self.filename_title = path.stem
        identity = hashlib.sha256(path.name.encode() + b"\x00" + data).hexdigest()
        self.id = f"doc-{identity}"
        self.format = format_
        self.blocks = []
        self.headings = []
        self.metadata_title = None
        self.styled_title = None
        self.pdf_bookmarks = []

    def add(self, block_type, content, locator, *, heading_level=None, **details):
        index = len(self.blocks)
        block_id = f"{self.id}:b{index + 1:05}"
        if heading_level is not None:
            while self.headings and self.headings[-1][0] >= heading_level:
                self.headings.pop()
        parent = details.pop("parent_block_id", self.headings[-1][2] if self.headings else None)
        if heading_level is not None:
            self.headings.append((heading_level, content, block_id))
        position = details.pop("position", {})
        source = DocumentSource(
            evidence_id=f"{block_id}:source", document=self.name,
            locator=locator, origin="explicit", **position,
        )
        block = DocumentBlock(
            block_id=block_id, document_id=self.id, block_type=block_type, content=content,
            section_path=[heading[1] for heading in self.headings], source=source, order_index=index,
            parent_block_id=parent, heading_level=heading_level, **details,
        )
        self.blocks.append(block)
        return block

    def set_table(self, block, rows, header_rows, basis, positions=None):
        cells = []
        for i, row in enumerate(rows, 1):
            cells.append([])
            for j, text in enumerate(row, 1):
                bbox = positions[i - 1][j - 1] if positions else None
                source = block.source.model_copy(update={
                    "evidence_id": f"{block.block_id}:r{i}c{j}",
                    "locator": f"{block.source.locator} / row {i} / column {j}",
                    "row": i, "column": j, "bbox": bbox or block.source.bbox,
                })
                cells[-1].append(TableCell(text=text or "", source=source))
        block.table = TableData(rows=cells, header_rows=header_rows, header_basis=basis)
        block.content = "\n".join(" | ".join(cell.text.replace("\n", " ") for cell in row) for row in cells)

    def finish(self):
        _link_blocks(self.blocks)
        first_heading = next((block.content for block in self.blocks if block.block_type == "heading"), None)
        parsed = any(block.content.strip() and block.parse_status != "unparsed" for block in self.blocks)
        incomplete = any(block.parse_status != "parsed" for block in self.blocks)
        return ParsedDocument(
            document_id=self.id, name=self.name,
            title=self.metadata_title or self.styled_title or first_heading or self.filename_title,
            title_basis="metadata" if self.metadata_title else "heading" if self.styled_title or first_heading else "filename",
            file_format=self.format, parse_status="partial" if parsed and incomplete else "parsed" if parsed else "unparsed",
            blocks=self.blocks, pdf_bookmarks=self.pdf_bookmarks,
        )


def _link_blocks(blocks):
    targets = {}
    for i, block in enumerate(blocks):
        if block.block_type != "caption":
            continue
        match = CAPTION.match(block.content)
        if match:
            targets.setdefault(_label(match[1]), []).append(block)
        media_kind = "table" if match and _label(match[1]).startswith("表") else "image"
        neighbors = blocks[max(0, i - 1):i] + blocks[i + 1:i + 2]
        candidates = [
            item for item in neighbors if item.block_type == media_kind
            and item.section_path == block.section_path and item.source.page == block.source.page
        ]
        if len(candidates) == 1:
            block.related_block_ids.append(candidates[0].block_id)
            candidates[0].related_block_ids.append(block.block_id)

    headings = {}
    anchors = {}
    for block in blocks:
        for anchor in block.anchor_ids:
            anchors.setdefault(anchor, []).append(block)
        if block.block_type == "heading":
            slug = re.sub(r"[^\w\- ]", "", block.content.lower()).replace(" ", "-")
            headings.setdefault(slug, []).append(block)
            match = NUMBERED_HEADING.match(block.content)
            if match:
                targets.setdefault(f"section:{match[1]}", []).append(block)
    for block in blocks:
        labels = [*_labels_in(block.content), *block.reference_labels,
                  *(f"section:{match[1]}" for match in SECTION_REFERENCE.finditer(block.content))]
        block.reference_labels = list(dict.fromkeys(labels))
        for label in block.reference_labels:
            if label.startswith("#"):
                anchor = unquote(label[1:])
                matches = anchors.get(anchor) or headings.get(anchor, [])
            else:
                matches = targets.get(label, [])
            if len(matches) == 1 and matches[0] is not block and matches[0].block_id not in block.related_block_ids:
                block.related_block_ids.append(matches[0].block_id)
    for lead, table in zip(blocks, blocks[1:]):
        if (table.block_type == "table" and lead.block_type == "paragraph" and lead.content.endswith((":", "："))
                and lead.section_path == table.section_path and lead.source.page == table.source.page):
            table.related_block_ids.append(lead.block_id)
            lead.related_block_ids.append(table.block_id)


def _labels_in(text):
    return [_label(match[0]) for match in LABEL.finditer(text)]


def _kind(text):
    return "caption" if CAPTION.match(text) else "paragraph"


def _word_heading(paragraph):
    style = paragraph.style
    explicit = paragraph._p.xpath("./w:pPr/w:outlineLvl")
    seen = set()
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        levels = explicit or style.element.xpath("./w:pPr/w:outlineLvl")
        if levels:
            value = levels[0].get(qn("w:val"))
            return int(value) + 1 if value and value.isdigit() and int(value) < 9 else None
        match = re.fullmatch(r"(?:Heading|标题)\s*(\d+)", style.name, re.I)
        if match:
            return int(match[1])
        style = style.base_style
    return None


def _word_media(builder, element, location, position, parent=None):
    for drawing in element.xpath(".//w:drawing | .//w:pict | .//w:object"):
        refs = [node.get(qn("r:embed")) or node.get(qn("r:link")) for node in drawing.iter(qn("a:blip"))]
        alt = [node.get("descr") or node.get("title") for node in drawing.iter(qn("wp:docPr"))]
        builder.add(
            "image", " ".join(filter(None, alt)), location, position=position,
            asset_ref=",".join(filter(None, refs)) or None, raw_structure=etree.tostring(drawing, encoding="unicode"),
            parent_block_id=parent, parse_status="partial" if any(alt) else "unparsed",
            issue="DOCX 图片、图纸或嵌入对象已定位，视觉内容未解析",
        )
    for math in (node for node in element.iter() if node.tag == qn("m:oMath")
                 or node.tag == qn("m:oMathPara") and not any(child.tag == qn("m:oMath") for child in node.iter())):
        text = "".join(node.text or "" for node in math.iter(qn("m:t")))
        builder.add(
            "formula", text, location, position=position, raw_structure=etree.tostring(math, encoding="unicode"),
            parent_block_id=parent, parse_status="partial",
            issue="已保留原始 Word 数学结构，公式语义未解析",
        )


def _docx(builder, data):
    document = Document(io.BytesIO(data))
    builder.metadata_title = document.core_properties.title.strip() or None
    paragraph_no = table_no = 0
    for child in document.element.body:
        if child.tag == qn("w:p"):
            paragraph_no += 1
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            position = {"paragraph": paragraph_no}
            location = f"body paragraph {paragraph_no}"
            level = _word_heading(paragraph) if text else None
            block = None
            if text:
                if paragraph.style.style_id == "Title" and not builder.styled_title:
                    builder.styled_title = " ".join(text.split())
                is_caption = _kind(text) == "caption" or paragraph.style.name.casefold() in {"caption", "题注"}
                anchors = [item.get(qn("w:name")) for item in child.xpath(".//w:bookmarkStart")]
                links = [item.get(qn("w:anchor")) for item in child.xpath(".//w:hyperlink")]
                block = builder.add("heading" if level else "caption" if is_caption else "paragraph",
                                    text, location, heading_level=level, position=position,
                                    anchor_ids=list(filter(None, anchors)),
                                    reference_labels=[f"#{link}" for link in links if link])
            _word_media(builder, child, location, position,
                        block.block_id if block else builder.headings[-1][2] if builder.headings else None)
        elif child.tag == qn("w:tbl"):
            table_no += 1
            table = Table(child, document)
            location = f"body table {table_no}"
            position = {"table": table_no}
            block = builder.add("table", "", location, position=position)
            headers = [
                i for i, row in enumerate(table.rows, 1)
                if any(flag.get(qn("w:val"), "1").lower() not in {"0", "false", "off"}
                       for flag in row._tr.xpath("./w:trPr/w:tblHeader"))
            ]
            rows = [row.grid_cols_before * [""] + [cell.text for cell in row.cells] for row in table.rows]
            nested = child.xpath(".//w:tc/w:tbl")
            if nested:
                block.raw_structure = child.xml
                block.parse_status = "partial"
                block.issue = "检测到嵌套表格，已保存原始 XML"
            look = child.xpath("./w:tblPr/w:tblLook")
            first_row = bool(rows and look and look[0].get(qn("w:firstRow")) in {"1", "true", "on"})
            builder.set_table(block, rows, headers or ([1] if first_row else []),
                              "explicit" if headers else "inferred" if first_row else "unknown")
            for i, row in enumerate(table.rows, 1):
                for j, cell in enumerate(row.cells, row.grid_cols_before + 1):
                    _word_media(builder, cell._tc, f"{location} / row {i} / column {j}",
                                {**position, "row": i, "column": j}, block.block_id)
        elif child.tag != qn("w:sectPr"):
            builder.add("unsupported", "", f"body element {child.tag.split('}')[-1]}",
                        raw_structure=etree.tostring(child, encoding="unicode"), parse_status="unparsed", issue="未支持的 DOCX 正文元素")
    for part in document.part.package.parts:
        if re.search(r"/(?:header\d+|footer\d+|footnotes|endnotes|comments)\.xml$", str(part.partname)):
            builder.add("unsupported", "", str(part.partname), raw_structure=part.blob.decode("utf-8", errors="replace"),
                        parse_status="unparsed", issue="DOCX 附属部件已保留 XML，尚未纳入正文解析")


def _pdf_heading(text):
    if "\n" in text or len(text) > 120:
        return None
    if CHAPTER.match(text):
        return 1
    match = NUMBERED_HEADING.match(text)
    if match and "." in match[1]:
        return match[1].count(".") + 1
    return None


def _pdf(builder, data):
    with pymupdf.open(stream=data, filetype="pdf") as document:
        if document.needs_pass:
            raise ValueError("PDF 已加密，需提供可读取的版本")
        builder.metadata_title = (document.metadata or {}).get("title", "").strip() or None
        bookmarks = {}
        for level, title, page in document.get_toc():
            if title.strip():
                builder.pdf_bookmarks.append(PdfBookmark(title=title, level=level, page=page if page > 0 else None))
            if page > 0 and title.strip():
                bookmarks.setdefault(page, {})[title.strip()] = level
        for page in document:
            number = page.number + 1
            page_location = f"page {number}"
            items = []
            try:
                tables = page.find_tables().tables
            except (RuntimeError, ValueError, TypeError) as error:
                tables = []
                builder.add("unsupported", "", page_location, position={"page": number},
                            parse_status="partial", issue=f"PDF 表格探测失败：{type(error).__name__}")
            for i, table in enumerate(tables, 1):
                rows = table.extract()
                items.append((table.bbox, "table", (i, rows, table)))
            text_found = False
            for item in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
                if item["type"] != 0:
                    continue
                text = "\n".join("".join(span["text"] for span in line["spans"]) for line in item["lines"]).strip()
                if not text:
                    continue
                text_found = True
                rectangle = pymupdf.Rect(item["bbox"])
                normalize = lambda value: re.sub(r"\s+", "", value)
                if any(pymupdf.Rect(table.bbox).contains(rectangle) and
                       all(any(normalize(line) in normalize(cell or "") for row in rows for cell in row)
                           for line in text.splitlines() if line.strip())
                       for _, kind, payload in items if kind == "table" for _, rows, table in [payload]):
                    continue
                items.append((item["bbox"], "text", text))
            for image in page.get_image_info(xrefs=True):
                items.append((image["bbox"], "image", image["xref"]))
            drawings = [drawing["rect"] for drawing in page.get_drawings()
                        if not any(pymupdf.Rect(table.bbox).contains(drawing["rect"]) for table in tables)]
            if drawings:
                rect = pymupdf.Rect(drawings[0])
                for other in drawings[1:]:
                    rect.include_rect(other)
                items.append((tuple(rect), "drawing", None))
            for bbox, kind, payload in sorted(items, key=lambda item: (item[0][1], item[0][0])):
                position = {"page": number, "bbox": tuple(bbox)}
                if kind == "text":
                    level = bookmarks.get(number, {}).get(payload) or _pdf_heading(payload)
                    formula = not level and bool(re.search(r"[∫∑√∂∏]", payload))
                    builder.add("heading" if level else "formula" if formula else _kind(payload), payload, page_location,
                                heading_level=level, position=position,
                                raw_structure=payload if formula else None,
                                parse_status="partial" if formula else "parsed",
                                issue="PDF 公式保留可提取的字符，公式布局与语义未解析" if formula else None)
                elif kind == "table":
                    index, rows, table = payload
                    position["table"] = index
                    block = builder.add("table", "", f"{page_location} / table {index}", position=position)
                    first_row_header = bool(rows and not table.header.external and any(table.header.names))
                    builder.set_table(block, rows, [1] if first_row_header else [],
                                      "inferred" if first_row_header else "unknown",
                                      [[tuple(cell) if cell else None for cell in row.cells] for row in table.rows])
                else:
                    builder.add("image", "", page_location, position=position, asset_ref=f"xref:{payload}" if payload else None,
                                parse_status="unparsed",
                                issue="PDF 矢量图形区域未解析" if kind == "drawing" else "PDF 图片已定位，视觉内容未解析")
            if not text_found:
                builder.add("unsupported", "", page_location, position={"page": number, "bbox": tuple(page.rect)},
                            parse_status="unparsed", issue="本页没有可提取文本，可能为空白页、扫描件或图纸；未运行 OCR")


def _lines(builder, text, markdown):
    lines = text.splitlines()
    if markdown:
        tokens = MarkdownIt("commonmark").enable("table").parse(text)
        used = set()
        for index, token in enumerate(tokens):
            if token.map is None or token.level != 0:
                continue
            start, end = token.map
            if start in used:
                continue
            used.update(range(start, end))
            raw = "\n".join(lines[start:end])
            position = {"line_start": start + 1, "line_end": end}
            location = f"lines {start + 1}-{end}"
            if token.type == "heading_open":
                builder.add("heading", tokens[index + 1].content, location,
                            position=position, heading_level=int(token.tag[1:]))
            elif token.type == "table_open":
                rows, row_positions = [], []
                row_start = start
                for child in tokens[index + 1:]:
                    if child.type == "table_close":
                        break
                    if child.type == "tr_open":
                        rows.append([])
                        row_start = child.map[0] if child.map else row_start
                        row_positions.append(row_start + 1)
                    if child.type == "inline":
                        rows[-1].append(child.content)
                block = builder.add("table", raw, location, position=position, raw_structure=raw)
                builder.set_table(block, rows, [1], "explicit")
                for row, line_number in zip(block.table.rows, row_positions):
                    for cell in row:
                        cell.source = cell.source.model_copy(update={
                            "line_start": line_number, "line_end": line_number,
                            "locator": f"line {line_number} / column {cell.source.column}",
                        })
            else:
                end_index = index + 1
                if token.nesting == 1:
                    while end_index < len(tokens) and not (tokens[end_index].level == 0 and tokens[end_index].nesting == -1):
                        end_index += 1
                inlines = [child for item in tokens[index:end_index] for child in item.children or []]
                images = [child for child in inlines if child.type == "image"]
                links = [child.attrGet("href") for child in inlines if child.type == "link_open"]
                block = None
                is_formula = raw.strip().startswith(("$$", "\\[")) or token.info.strip().lower() in {"math", "latex"}
                if not images or any(child.type == "text" and child.content.strip() for child in inlines):
                    block = builder.add("formula" if is_formula else _kind(raw), raw, location,
                                        position=position, reference_labels=[link for link in links if link and link.startswith("#")],
                                        raw_structure=raw if is_formula else None,
                                        parse_status="partial" if is_formula else "parsed",
                                        issue="已保留公式原文，公式语义未解析" if is_formula else None)
                for image in images:
                    builder.add("image", image.content, location, position=position, asset_ref=image.attrGet("src"),
                                parent_block_id=block.block_id if block else builder.headings[-1][2] if builder.headings else None,
                                parse_status="partial" if image.content else "unparsed",
                                issue="Markdown 图片引用已保留，视觉内容未解析")
        # Reference definitions and other source lines without rendered blocks remain queryable.
        for offset, line in enumerate(lines, 1):
            if line.strip() and offset - 1 not in used:
                builder.add("paragraph", line, f"line {offset}", position={"line_start": offset, "line_end": offset},
                            parse_status="partial", issue="已保留未渲染的 Markdown 源行")
        builder.blocks.sort(key=lambda block: block.source.line_start)
        for i, block in enumerate(builder.blocks):
            block.order_index = i
        return

    start = 0
    paragraph = []

    def flush(end):
        if paragraph:
            content = "\n".join(paragraph)
            formula = content.lstrip().startswith(("$$", "\\["))
            builder.add("formula" if formula else _kind(content), content, f"lines {start}-{end}",
                        position={"line_start": start, "line_end": end}, raw_structure=content if formula else None,
                        parse_status="partial" if formula else "parsed",
                        issue="已保留公式原文，公式语义未解析" if formula else None)
            paragraph.clear()

    for i, line in enumerate(lines, 1):
        match = MARKER.match(line)
        if match or CHAPTER.match(line):
            flush(i - 1)
            builder.add("heading", match[2] if match else line, f"line {i}",
                        heading_level=len(match[1]) if match else 1, position={"line_start": i, "line_end": i})
        elif not line.strip():
            flush(i - 1)
        else:
            if not paragraph:
                start = i
            paragraph.append(line)
    flush(len(lines))


FORMATS = {".docx": "docx", ".pdf": "pdf", ".txt": "txt", ".md": "markdown", ".markdown": "markdown"}


def parse_document(file_path: str | Path) -> ParsedDocument:
    path = Path(file_path)
    format_ = FORMATS.get(path.suffix.lower())
    if format_ is None:
        raise ValueError(f"不支持的文档类型：{path.suffix}")
    data = path.read_bytes()
    builder = _Builder(path, data, format_)
    if format_ in {"docx", "pdf"}:
        parser = _docx if format_ == "docx" else _pdf
        try:
            parser(builder, data)
        except (BadZipFile, PackageNotFoundError, pymupdf.FileDataError, etree.XMLSyntaxError) as error:
            builder.add("unsupported", "", "file", parse_status="unparsed",
                        issue=f"文档容器或 XML 无法读取：{type(error).__name__}")
    else:
        try:
            encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            text = data.decode(encoding)
        except UnicodeDecodeError as error:
            builder.add("unsupported", "", "file", parse_status="unparsed",
                        issue=f"无法按 {encoding} 解码，错误起始字节 {error.start}")
        else:
            _lines(builder, text, format_ == "markdown")
    if not builder.blocks:
        builder.add("unsupported", "", "file", parse_status="unparsed", issue="未找到非空文档内容")
    return builder.finish()
