from document.chunker import ChunkConfig, chunk_document
from document.evidence_index import build_evidence_index
from document.parser import parse_document


def test_coherent_controls_and_multiple_roles_are_kept_together(tmp_path):
    path = tmp_path / "industrial.md"
    path.write_text(
        "# 循环冷却\n\n"
        "当入口温度达到85℃且回路压力低于上限时，控制器检测到工况有效，\n\n"
        "则控制器将泵调到1200 r/min，并由阀组开启回流；结果记录在运行日志中。\n\n"
        "## 维护\n\n切断电源后检查阀组。\n",
        encoding="utf-8",
    )
    doc = parse_document(path)
    chunks = chunk_document(doc, ChunkConfig(target_tokens=63))
    assert any(all(term in chunk.content for term in ["85℃", "控制器", "泵", "阀组", "运行日志"])
               for chunk in chunks)
    maintenance = chunks[-1]
    assert maintenance.section_path == ["循环冷却", "维护"]
    assert "运行日志" in maintenance.context.previous_excerpt
    assert "运行日志" not in maintenance.content


def test_oversized_prose_and_table_keep_exact_slices_and_headers(tmp_path):
    path = tmp_path / "machining.md"
    rows = "\n".join(f"| AX-{i} | {i} mm |" for i in range(30))
    path.write_text("# 加工\n\n" + "操作员先确认工件。随后夹紧并记录风险。 " * 90
                    + "\n\n| 工件 | 直径 (mm) |\n| --- | --- |\n" + rows, encoding="utf-8")
    doc = parse_document(path)
    chunks = chunk_document(doc, ChunkConfig(target_tokens=50))
    assert len(chunks) > 10
    assert all(chunk.token_count_kind == "estimated" for chunk in chunks)
    for block in doc.blocks:
        recovered = "".join(block.content[item.start:item.end]
                            for chunk in chunks for item in chunk.slices if item.block_id == block.block_id)
        assert recovered == block.content
    table = next(block for block in doc.blocks if block.table)
    assert any(table.block_id in chunk.context.table_headers and "直径 (mm)" not in chunk.content for chunk in chunks)
    index = build_evidence_index(doc, chunks)
    cell = table.table.rows[-1][1]
    evidence = index.lookup(cell.source.evidence_id)
    assert evidence.original_text == "29 mm" and len(evidence.chunk_ids) == 1
    assert index.lookup(table.block_id).original_text == table.content
    assert all(chunk.next_chunk_id == chunks[i + 1].chunk_id for i, chunk in enumerate(chunks[:-1]))
