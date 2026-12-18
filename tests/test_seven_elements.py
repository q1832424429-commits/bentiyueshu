import os
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from services.specification_loader import SpecificationLoader


EXPECTED_FIELDS = {
    "Entity": "entity_id name definition entity_type parent_class business_scope aliases source",
    "Attribute": "attribute_name definition owner value datatype unit value_semantics conditions source",
    "Relation": "relation_id source_entity relation_type target_entity direction conditions source",
    "State": "state_type state_subject state_value conditions time source",
    "Event": "event_type description participants trigger_or_occurrence_condition occurrence_status time location outcome source",
    "Action": "action_type executor target operation method parameters conditions execution_status result source",
    "Rule": "rule_type applies_to conditions conclusion_or_requirement constraint_level exceptions source",
}


def test_fixed_field_names_and_totals():
    spec = SpecificationLoader().load_seven_elements()
    assert list(spec.elements) == list(EXPECTED_FIELDS)
    for name, field_names in EXPECTED_FIELDS.items():
        assert list(spec.elements[name].fields) == field_names.split()
    assert spec.field_counts["合计"].model_dump() == {"M": 35, "C": 20, "O": 1, "total": 56}
    assert list(spec.common_fields) == [
        "record_id", "source", "assertion_kind", "time", "location", "version", "verification_status"
    ]


def test_original_docx_text_matches_configuration():
    docx = os.getenv("ONTOLOGY_SPEC_DOCX")
    if not docx:
        pytest.skip("set ONTOLOGY_SPEC_DOCX to compare against the original Word document")

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with ZipFile(Path(docx)) as document:
        root = ElementTree.fromstring(document.read("word/document.xml"))
    body = list(root.find("w:body", ns))

    def text(element):
        return "".join(item.text or "" for item in element.findall(".//w:t", ns)).strip()

    def paragraph(number):
        return text(body[number - 1])

    def table(number):
        return [
            [text(cell) for cell in row.findall("w:tc", ns)]
            for row in body[number - 1].findall("w:tr", ns)
        ][1:]

    loader = SpecificationLoader()
    spec = loader.load_seven_elements()
    boundaries = loader.load_semantic_boundaries()

    assert spec.title == paragraph(1)
    assert spec.version == boundaries.version == paragraph(2)
    assert spec.scope == paragraph(3).split("\u3000", 1)[1]
    assert [[level, entry.label, entry.description] for level, entry in spec.field_levels.items()] == table(5)
    assert spec.field_level_note == paragraph(6)
    for section in (8, 15, 21, 28, 34, 41, 47):
        _, label, element = paragraph(section).split()
        configured = spec.elements[element]
        assert configured.label == label
        assert configured.definition == paragraph(section + 1)
        assert [[name, field.label, field.level, field.description]
                for name, field in configured.fields.items()] == table(section + 3)
        assert boundaries.element_boundaries[element] == paragraph(section + 4).split("\u3000", 1)[1]
        assert configured.example == paragraph(section + 5).split("\u3000", 1)[1]

    assert [[key, field.level, field.description] for key, field in spec.common_fields.items()] == table(56)
    assert spec.common_field_notes == [paragraph(55), paragraph(57)]
    assert [[key, val.structure, val.purpose] for key, val in spec.common_structures.items()] == table(59)
    assert spec.common_structure_note == paragraph(60)
    assert [[label, str(count.M), str(count.C), str(count.O), str(count.total)]
            for label, count in spec.field_counts.items()] == table(62)
    assert spec.field_count_note == paragraph(63)
    assert list(boundaries.conflict_resolution.items()) == [tuple(row) for row in table(66)]
    assert boundaries.general_principle == paragraph(67)
    assert [[spec.elements[element].label, question]
            for element, question in boundaries.classification_questions.items()] == table(69)
    assert spec.baseline_status == paragraph(70)
