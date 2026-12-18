import io

import pymupdf
from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.shared import Inches

from document.parser import parse_document


def test_docx_headings_tables_formula_and_picture(tmp_path):
    word = Document()
    word.core_properties.title = "工业控制规范"
    word.add_heading("动力系统", 1)
    word.add_heading("压力控制", 2)
    word.add_paragraph("检测压力后关闭进气阀，详见图1。")
    table = word.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "参数"
    table.cell(0, 1).text = "值 (MPa)"
    table.cell(1, 0).text = "压力上限"
    table.cell(1, 1).text = "2.5"
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    math = word.add_paragraph()
    math._p.append(parse_xml('<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:r><m:t>p = F/A</m:t></m:r></m:oMath>'))
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 10, 10), False)
    pixmap.clear_with(160)
    word.add_picture(io.BytesIO(pixmap.tobytes("png")), width=Inches(1))
    word.add_paragraph("图1 控制装置", style="Caption")
    path = tmp_path / "工业控制.docx"
    word.save(path)

    result = parse_document(path)
    assert result.title == "工业控制规范"
    assert result.parse_status == "partial"
    headings = [block for block in result.blocks if block.block_type == "heading"]
    assert [block.heading_level for block in headings] == [1, 2]
    assert headings[1].section_path == ["动力系统", "压力控制"]
    assert headings[1].parent_block_id == headings[0].block_id
    assert all(block.source.page is None for block in result.blocks)
    table = next(block for block in result.blocks if block.table)
    assert table.table.header_rows == [1]
    assert table.table.rows[0][1].text == "值 (MPa)"
    cell = table.table.rows[1][1]
    assert (cell.text, cell.source.table, cell.source.row, cell.source.column) == ("2.5", 1, 2, 2)
    formula = next(block for block in result.blocks if block.block_type == "formula")
    assert formula.content == "p = F/A"
    assert "oMath" in formula.raw_structure
    image = next(block for block in result.blocks if block.block_type == "image")
    caption = next(block for block in result.blocks if block.block_type == "caption")
    paragraph = next(block for block in result.blocks if "详见" in block.content)
    assert image.asset_ref and image.parse_status == "unparsed"
    assert image.block_id in caption.related_block_ids
    assert caption.block_id in paragraph.related_block_ids


def test_pdf_text_coordinates_and_unparsed_scan(tmp_path):
    path = tmp_path / "technical.pdf"
    with pymupdf.open() as pdf:
        front = pdf.new_page()
        front.insert_text((70, 90), "1.1 Pressure control")
        front.insert_text((80, 140), "Close inlet valve if pressure rises.")
        front.insert_text((72, 220), "Parameter")
        front.insert_text((220, 220), "Limit (MPa)")
        front.insert_text((72, 250), "Pressure")
        front.insert_text((220, 250), "2.5")
        for x in (65, 210, 320):
            front.draw_line((x, 205), (x, 260))
        for y in (205, 228, 260):
            front.draw_line((65, y), (320, y))
        page = pdf.new_page()
        image = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 12, 12), False)
        image.clear_with(120)
        page.insert_image((40, 40, 300, 300), stream=image.tobytes("png"))
        pdf.set_toc([[1, "1.1 Pressure control", 1]])
        pdf.save(path)
    result = parse_document(path)
    body = next(block for block in result.blocks if "Close inlet" in block.content)
    assert result.pdf_bookmarks[0].title == "1.1 Pressure control"
    assert result.pdf_bookmarks[0].page == 1
    assert body.source.page == 1
    assert body.source.bbox[0] == 80
    assert body.source.bbox[1] < 140 < body.source.bbox[3]
    table = next(block for block in result.blocks if block.block_type == "table")
    assert table.table.rows[0][1].text == "Limit (MPa)"
    assert table.table.rows[1][1].text == "2.5"
    assert table.table.rows[1][1].source.bbox
    assert result.parse_status == "partial"
    assert any(block.source.page == 2 and block.issue and "OCR" in block.issue for block in result.blocks)


def test_markdown_table_reference_and_txt_lines(tmp_path):
    path = tmp_path / "process.md"
    path.write_text("# 工艺\n\n参见[检测](#检测)。\n\n## 检测\n\n| 参数 | 数值 (mm) |\n| --- | --- |\n| 间隙 | 2 |\n\n![装配图](assembly.png)\n\n图1 装配示意\n", encoding="utf-8")
    result = parse_document(path)
    table = next(block for block in result.blocks if block.table)
    assert [cell.text for cell in table.table.rows[0]] == ["参数", "数值 (mm)"]
    assert table.table.rows[1][1].source.line_start == 9
    paragraph = next(block for block in result.blocks if "参见" in block.content)
    heading = next(block for block in result.blocks if block.content == "检测")
    assert heading.block_id in paragraph.related_block_ids
    image = next(block for block in result.blocks if block.block_type == "image")
    assert image.asset_ref == "assembly.png" and image.source.line_start == 11
    text = tmp_path / "work.txt"
    text.write_text("第一章 装配\n\n先定位，后拧紧。\n\n$$ p=F/A $$\n", encoding="utf-8-sig")
    result = parse_document(text)
    assert result.blocks[1].source.line_start == 3
    assert result.blocks[2].block_type == "formula"
    assert result.blocks[2].source.line_start == 5


def test_corrupt_document_has_an_explicit_parse_issue(tmp_path):
    path = tmp_path / "broken.docx"
    path.write_bytes(b"not a Word container")
    document = parse_document(path)
    assert document.parse_status == "unparsed"
    assert document.blocks[0].source.locator == "file"
    assert "无法读取" in document.blocks[0].issue
