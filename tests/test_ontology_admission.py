import pytest

from evaluation.ontology_admission import screen
from schemas.candidate import OntologyCandidate
from test_ontology_identifier import candidate, claim, inputs


@pytest.fixture
def assess(tmp_path):
    _, index = inputs(
        tmp_path,
        "# 工况目录\n\n传感器监测液压泵。液压泵出口压力升高。液压泵处于停机状态。"
        "传感器识别液压泵压力超限事件。操作员启动液压泵。液压泵必须保持清洁。",
        extension="md",
    )
    entries = {entry.original_text: entry for entry in index.by_evidence.values()}
    blocks = {entry.block_id: "heading" if text == "工况目录" else "paragraph" for text, entry in entries.items()}
    names = {"sensor": "传感器", "pump": "液压泵"}

    def check(kind, name, text, details, *, expected):
        entry = next(entry for passage, entry in entries.items() if text in passage)
        proof = {"document_id": index.document_id, "block_id": entry.block_id,
                 "evidence_id": entry.source.evidence_id, "quote": text}
        fields = {key: [claim(item, proof) for item in value] if isinstance(value, list) else claim(value, proof)
                  for key, value in details.items()}
        item = OntologyCandidate.model_validate(candidate("item", kind, name, proof, **fields))
        assert (not screen(item, names, index, blocks)) is expected

    return check


@pytest.mark.parametrize(("kind", "name", "text", "details"), [
    ("Entity", "液压泵", "传感器监测液压泵", {}),
    ("Attribute", "出口压力", "液压泵出口压力升高", {"owner_types": ["pump"]}),
    ("Relation", "监测", "传感器监测液压泵", {"source_concepts": ["sensor"], "target_concepts": ["pump"]}),
    ("State", "停机状态", "液压泵处于停机状态", {"owner_types": ["pump"], "state_values": ["停机"]}),
    ("Event", "压力超限事件", "传感器识别液压泵压力超限事件",
     {"participants": [{"concept_ref": "pump", "role": "受监测设备"}],
      "event_type": "压力超限事件", "occurrence_semantics": "type_definition"}),
    ("Action", "启动", "操作员启动液压泵", {"target_types": ["pump"], "operation": "启动"}),
    ("Rule", "清洁要求", "液压泵必须保持清洁",
     {"applies_to": ["pump"], "conclusion_or_requirement": "保持清洁", "constraint_nature": "mandatory"}),
])
def test_direct_evidence_passes_minimal_screening(assess, kind, name, text, details):
    assess(kind, name, text, details, expected=True)


@pytest.mark.parametrize(("kind", "name", "text", "details"), [
    ("Entity", "工况目录", "工况目录", {}),
    ("Attribute", "出口压力", "液压泵出口压力升高", {"owner_types": ["sensor"]}),
    ("Relation", "监测", "传感器监测液压泵", {"source_concepts": ["pump"], "target_concepts": ["sensor"]}),
    ("Relation", "监测", "传感器监测液压泵", {"source_concepts": ["sensor"]}),
    ("State", "停机状态", "液压泵处于停机状态", {"owner_types": ["sensor"], "state_values": ["停机"]}),
    ("Event", "压力超限事件", "传感器识别液压泵压力超限事件",
     {"participants": [{"concept_ref": "pump", "role": "受监测设备"}],
      "event_type": "压力超限事件", "occurrence_semantics": "observed"}),
    ("Action", "启动", "操作员启动液压泵", {"target_types": ["sensor"], "operation": "启动"}),
    ("Rule", "清洁要求", "液压泵出口压力升高",
     {"applies_to": ["pump"], "conclusion_or_requirement": "保持清洁", "constraint_nature": "mandatory"}),
])
def test_insufficient_evidence_goes_to_review(assess, kind, name, text, details):
    assess(kind, name, text, details, expected=False)
