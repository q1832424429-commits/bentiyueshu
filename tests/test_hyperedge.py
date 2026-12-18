from copy import deepcopy

import pytest
from pydantic import ValidationError

from schemas.common import (
    Condition,
    ConditionGroup,
    Evidence,
    KnowledgeReference,
    KnowledgeRegistry,
    TimeQualifier,
    Unknown,
    Value,
)
from schemas.hyperedge import Hyperedge, HyperedgeType, Parameter


SOURCE = [{"document": "合成验证样例", "locator": "§1", "origin": "explicit"}]

SCENARIOS = [
    (
        "汽车热管理", "loop-control",
        [("coolant_pump", "pump-1", "Pump", "Entity"),
         ("thermal_state", "thermal-1", "CoolantState", "State"),
         ("control_strategy", "rule-1", "CoolingStrategy", "Rule")],
        "speed-setting", "PumpSpeed", "coolant_pump", 1200, "r/min",
    ),
    (
        "机械加工", "machining-setup",
        [("workpiece", "workpiece-1", "Workpiece", "Entity"),
         ("cutter", "cutter-1", "CuttingTool", "Entity"),
         ("machining_step", "step-1", "MachiningStep", "Action")],
        "feed-setting", "FeedRate", "cutter", 180, "mm/min",
    ),
    (
        "装配检测", "inspection-context",
        [("assembly", "assembly-1", "Assembly", "Entity"),
         ("inspection_event", "inspection-1", "Inspection", "Event"),
         ("fixture_mount", "mount-1", "FixtureMounting", "Relation")],
        "gauge-reading", "DiameterReading", "assembly", 18, "mm",
    ),
]


def scenario_payload(scenario):
    label, type_id, participants, param_node, param_type, owner, value, unit = scenario
    registry = KnowledgeRegistry(
        concepts={**{concept: element for _, _, concept, element in participants}, param_type: "Attribute"},
        nodes={**{node: concept for _, node, concept, _ in participants}, param_node: param_type},
    )
    type_data = {
        "type_id": type_id,
        "name": label,
        "definition": f"{label}多元关联样例",
        "role_definitions": [
            {"role_id": role, "name": role, "definition": f"样例角色 {role}",
             "allowed_concept_types": [concept], "min_participants": 1, "max_participants": 1,
             "source": SOURCE, "verification_status": "confirmed"}
            for role, _, concept, _ in participants
        ],
        "parameter_definitions": [
            {"parameter_id": "sample-parameter", "name": param_type, "definition": "样例参数",
             "attribute_type_ref": param_type, "owner_role": owner, "datatype": "integer", "unit": unit,
             "value_semantics": "设定值", "source": SOURCE, "verification_status": "confirmed"}
        ],
        "condition_definitions": [
            {"condition_id": "sample-condition", "name": "样例条件", "definition": "样例关联的适用条件",
             "allowed_structures": ["condition", "group"], "allowed_operators": [">=", "AND"],
             "source": SOURCE, "verification_status": "pending"}
        ],
        "constraints": [],
        "source": SOURCE,
        "version": "1",
        "verification_status": "confirmed",
    }
    instance_data = {
        "hyperedge_id": f"{type_id}-1",
        "hyperedge_type": type_id,
        "definition": f"一条{label}关联验证记录",
        "participants": [{"role": role, "node_ref": node} for role, node, _, _ in participants],
        "parameters": [
            {"attribute_ref": param_node, "owner_role": owner},
            {"value": value, "datatype": "integer", "unit": unit},
        ],
        "conditions": {
            "object": participants[0][1],
            "property": "sample-threshold",
            "operator": ">=",
            "value": {"value": value, "datatype": "integer", "unit": unit},
        },
        "source": SOURCE,
        "assertion_kind": "hypothesis",
        "verification_status": "pending",
        "time": {"kind": "有效", "instant": {"status": "unknown"}},
    }
    return type_data, instance_data, registry


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[scenario[0] for scenario in SCENARIOS])
def test_domain_scenarios_reference_multiple_elements(scenario):
    type_data, payload, registry = scenario_payload(scenario)
    edge_type = HyperedgeType.model_validate(type_data, context={"registry": registry})
    edge = Hyperedge.model_validate(payload, context={"registry": registry, "hyperedge_type": edge_type})
    assert len({registry.concepts[registry.concept_for(participant.node_ref)] for participant in edge.participants}) >= 2
    assert [item.role for item in edge.participants] == [entry[0] for entry in scenario[2]]
    assert isinstance(edge.participants[0].node_ref, KnowledgeReference)
    assert isinstance(edge.source[0], Evidence)
    assert isinstance(edge.conditions.value, Value)
    assert isinstance(edge.time, TimeQualifier)
    assert edge.parameters[0].value is None
    assert edge.parameters[1].datatype == edge.conditions.value.datatype
    assert edge.model_dump(mode="json")["participants"] == payload["participants"]


@pytest.mark.parametrize(
    "payload, error",
    [
        ({"value": 5}, "requires both value and datatype"),
        ({"datatype": "integer", "unit": "mm"}, "requires both value and datatype"),
        ({"attribute_ref": "attr", "value": 5}, "cannot be combined"),
        ({"attribute_ref": "attr", "unit": "mm"}, "cannot be combined"),
        ({"value": None, "datatype": "integer"}, "requires both value and datatype"),
        ({"attribute_ref": "attr", "owner_node_ref": "node"}, "requires owner_role"),
    ],
)
def test_invalid_parameter_forms(payload, error):
    with pytest.raises(ValidationError, match=error):
        Parameter.model_validate(payload)


def test_parameter_owner_must_be_an_existing_unambiguous_participant():
    _, payload, _ = scenario_payload(SCENARIOS[0])
    payload["parameters"][0]["owner_role"] = "missing-role"
    with pytest.raises(ValidationError, match="unknown participant role"):
        Hyperedge.model_validate(payload)
    payload["parameters"][0]["owner_role"] = "coolant_pump"
    payload["participants"].append({"role": "coolant_pump", "node_ref": "pump-2"})
    with pytest.raises(ValidationError, match="specify owner_node_ref"):
        Hyperedge.model_validate(payload)
    payload["parameters"][0]["owner_node_ref"] = "thermal-1"
    with pytest.raises(ValidationError, match="does not participate"):
        Hyperedge.model_validate(payload)
    payload["parameters"][0]["owner_node_ref"] = "pump-2"
    assert Hyperedge.model_validate(payload).parameters[0].owner_node_ref.root == "pump-2"


def test_type_and_instance_have_distinct_models_and_role_references_are_checked():
    type_data, payload, registry = scenario_payload(SCENARIOS[0])
    with pytest.raises(ValidationError):
        HyperedgeType.model_validate(payload)
    with pytest.raises(ValidationError):
        Hyperedge.model_validate(type_data)

    edge_type = HyperedgeType.model_validate(type_data)
    payload["participants"][-1]["role"] = "undeclared"
    with pytest.raises(ValidationError, match="unknown participant roles"):
        Hyperedge.model_validate(payload, context={"hyperedge_type": edge_type, "registry": registry})

    type_data["parameter_definitions"][0]["owner_role"] = "undeclared"
    with pytest.raises(ValidationError, match="unknown role.*parameter definition"):
        HyperedgeType.model_validate(type_data)
    payload["semantic_element"] = "Relation"
    with pytest.raises(ValidationError, match="Extra inputs"):
        Hyperedge.model_validate(payload)


def test_registry_rejects_unregistered_and_wrong_category_references():
    type_data, payload, registry = scenario_payload(SCENARIOS[1])
    config = {"registry": registry}
    bad_type = deepcopy(type_data)
    bad_type["role_definitions"][0]["allowed_concept_types"] = ["unknown-concept"]
    with pytest.raises(ValidationError, match="unknown concept reference"):
        HyperedgeType.model_validate(bad_type, context=config)
    missing_concept = HyperedgeType.model_validate(bad_type)
    with pytest.raises(ValidationError, match="unknown concept reference"):
        Hyperedge.model_validate(payload, context={**config, "hyperedge_type": missing_concept})

    bad_type = deepcopy(type_data)
    bad_type["parameter_definitions"][0]["attribute_type_ref"] = "Workpiece"
    with pytest.raises(ValidationError, match="must reference an Attribute concept"):
        HyperedgeType.model_validate(bad_type, context=config)

    bad_participant = deepcopy(payload)
    bad_participant["participants"][-1]["node_ref"] = "unknown-node"
    with pytest.raises(ValidationError, match="unknown node reference"):
        Hyperedge.model_validate(bad_participant, context=config)
    with pytest.raises(ValidationError, match="unknown node reference"):
        Hyperedge.model_validate(payload, context={"registry": KnowledgeRegistry(nodes={})})

    bad_condition = deepcopy(payload)
    bad_condition["conditions"]["value"] = "unknown-condition-node"
    with pytest.raises(ValidationError, match="unknown node reference"):
        Hyperedge.model_validate(bad_condition, context=config)

    bad_attribute = deepcopy(payload)
    bad_attribute["parameters"][0]["attribute_ref"] = "workpiece-1"
    with pytest.raises(ValidationError, match="must reference an Attribute node"):
        Hyperedge.model_validate(bad_attribute, context=config)


def test_condition_groups_and_pending_condition():
    atom = {"object": "meter", "property": "state", "operator": "equals",
            "value": {"value": "ready", "datatype": "string"}}
    parsed = ConditionGroup.model_validate({
        "operator": "AND",
        "conditions": [atom, {"operator": "OR", "conditions": [
            {"operator": "NOT", "conditions": [atom]},
            {"status": "pending_formalization", "text": "按原文限定执行"},
        ]}],
    })
    assert isinstance(parsed.conditions[0], Condition)
    assert parsed.conditions[1].conditions[0].operator == "NOT"
    assert parsed.conditions[1].conditions[1].text == "按原文限定执行"
    for operator, members in (("NOT", [atom, atom]), ("OR", [atom]), ("AND", [])):
        with pytest.raises(ValidationError, match="requires"):
            ConditionGroup.model_validate({"operator": operator, "conditions": members})


def test_unknown_and_unconfirmed_information_is_not_invented_or_enforced():
    type_data, payload, registry = scenario_payload(SCENARIOS[0])
    role = type_data["role_definitions"][-1]
    role.update(min_participants={"status": "unknown"}, max_participants={"status": "unknown"})
    another_role = type_data["role_definitions"][-2]
    another_role.update(min_participants=1, verification_status="pending")
    edge_type = HyperedgeType.model_validate(type_data)
    payload["participants"] = payload["participants"][:1]
    payload["conditions"] = {"status": "unknown"}
    edge = Hyperedge.model_validate(payload, context={"hyperedge_type": edge_type, "registry": registry})
    assert isinstance(edge_type.role_definitions[-1].min_participants, Unknown)
    assert isinstance(edge.conditions, Unknown)
    assert edge.version is None
    assert edge.time.instant.model_dump(exclude_none=True) == {"status": "unknown"}
    assert edge.parameters[0].unit is None

    type_data["role_definitions"][-2]["verification_status"] = "confirmed"
    edge_type = HyperedgeType.model_validate(type_data)
    with pytest.raises(ValidationError, match="requires at least 1 participants"):
        Hyperedge.model_validate(payload, context={"hyperedge_type": edge_type, "registry": registry})

    payload.pop("source")
    with pytest.raises(ValidationError, match="Field required"):
        Hyperedge.model_validate(payload)


def test_confirmed_type_checks_role_cardinality_and_concept():
    type_data, payload, registry = scenario_payload(SCENARIOS[2])
    edge_type = HyperedgeType.model_validate(type_data)
    config = {"hyperedge_type": edge_type, "registry": registry}
    too_many = deepcopy(payload)
    too_many["participants"].append({"node_ref": "inspection-1", "role": "fixture_mount"})
    with pytest.raises(ValidationError, match="allows at most 1 participants"):
        Hyperedge.model_validate(too_many, context=config)
    payload["participants"][-1]["node_ref"] = "inspection-1"
    with pytest.raises(ValidationError, match="not allowed for role"):
        Hyperedge.model_validate(payload, context=config)

    type_data["verification_status"] = "pending"
    Hyperedge.model_validate(payload, context={**config, "hyperedge_type": HyperedgeType.model_validate(type_data)})


def test_evidence_requires_an_identifiable_source():
    with pytest.raises(ValidationError, match="requires a locator"):
        Evidence(document="工艺文档", origin="inferred")
    with pytest.raises(ValidationError, match="requires a document or data_source"):
        Evidence(origin="inferred", excerpt="孤立文本")
    evidence = Evidence(data_source="test-record:42", origin="explicit")
    assert evidence.locator is None
