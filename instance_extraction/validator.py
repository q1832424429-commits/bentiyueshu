"""Conservative checks for instance records and document evidence."""
from collections import Counter

from identification.evidence_validator import evidence_catalog

REFERENCE_FIELDS = {"owner", "source_entity", "target_entity", "state_subject", "target", "executor"}


def validate_records(records, chunk, index, concepts, spec):
    catalog = {entry["evidence_id"]: entry["passages"] for entry in evidence_catalog(chunk, index)}
    types = {c["concept_id"]: c["element_type"] for c in concepts}
    counts = Counter(r.local_id for r in records)
    ids = {r.local_id for r in records}
    validated = []
    for record in records:
        errors = []
        if counts[record.local_id] != 1:
            errors.append("本块记录 ID 重复")
        if types.get(record.concept_id) != record.element_type.value:
            errors.append("概念 ID 不存在或七要素类型不一致")
        definitions = spec.elements[record.element_type].fields
        unknown = set(record.fields) - set(definitions)
        if unknown:
            errors.append("未知字段：" + "、".join(sorted(unknown)))
        for field, definition in definitions.items():
            if definition.level == "M" and field not in {"source", "definition"}:
                if field not in record.fields or record.fields[field] in (None, "", []):
                    errors.append("缺少必要字段：" + field)
        for proof in record.evidence:
            if proof.ref not in catalog or not any(proof.quote in part for part in catalog[proof.ref]):
                errors.append("证据无法在当前块逐字回查：" + proof.ref)
        for field in REFERENCE_FIELDS & record.fields.keys():
            value = record.fields[field]
            if isinstance(value, str) and value not in ids:
                errors.append("引用对象不存在：" + field)
        validated.append((record, errors))
    return validated
