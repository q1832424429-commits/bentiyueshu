from copy import deepcopy
import json

import pytest
from pydantic import ValidationError

from identification.identifier import IdentificationConfig, OntologyIdentifier
from schemas.hyperedge_candidate import HyperedgeCandidate
from services.llm_client import MockLLMClient
from test_ontology_identifier import PROFILE, candidate, claim, inputs, proof, response

SCENARIOS = [
    ("汽车热管理", "高温台架中，水泵与散热器在高温状态下联合匹配；水泵观察转速为1200 r/min。",
     [("pump", "Entity", "水泵", "循环部件"), ("radiator", "Entity", "散热器", "换热部件"),
      ("thermal", "State", "高温状态", "共同工况")], "pump", 1200, "r/min"),
    ("机械加工", "精铣工况下，刀具、工件与定位公差共同限定装夹匹配，实测工件尺寸为12 mm。",
     [("cutter", "Entity", "刀具", "切削部件"), ("piece", "Entity", "工件", "加工对象"),
      ("tolerance", "Attribute", "定位公差", "适用规格")], "piece", 12, "mm"),
    ("装配检测", "返工工况下，检测仪、装配件与连接状态共同构成测量结果的适用组合，装配件间隙测得2 mm。",
     [("meter", "Entity", "检测仪", "测量工具"), ("assembly", "Entity", "装配件", "被测对象"),
      ("connection", "State", "连接状态", "适用状态")], "assembly", 2, "mm"),
]


def make_case(data, case):
    domain, _, nodes, owner, value, unit = case
    evidence = proof(data, data["evidence_catalog"][-1])
    out = response(data)
    out["ontology_candidates"] = [candidate(local, kind, name, evidence) for local, kind, name, _ in nodes]
    out["ontology_candidates"].append(candidate("parameter", "Attribute", "观察参数", evidence))
    edge = {
        "candidate_id": "joint", "name": f"{domain}受工况限定的联合匹配",
        "definition": "在共同工况约束下适用的角色组合及其测量语境",
        "participant_candidates": [
            {"participant_id": local, "role_name": role, "role_semantics": f"样例的{role}",
             "concept_ref": local, "evidence": [evidence], "derivation_type": "inferred"}
            for local, _, _, role in nodes
        ],
        "parameter_candidates": [
            {"name": "观察参数", "owner_role": next(role for local, _, _, role in nodes if local == owner),
             "owner_participant_id": owner, "attribute_ref": "parameter",
             "observed_value": {"value": value, "datatype": "decimal", "unit": unit},
             "evidence": [evidence], "derivation_type": "explicit"}
        ],
        "condition_candidates": [claim(
            {"status": "pending_formalization", "text": evidence["quote"].split("，")[0]}, evidence, "design"
        )],
        "observed_example": {"kind": "illustration", "description": evidence["quote"],
                             "assertion_kind": "fact", "evidence": [evidence]},
        "construction_basis": {
            "joint_business_semantics": "角色组合与参数同属同一适用工况",
            "binary_decomposition_loses_meaning": True, "lost_meaning": "无法确定参数适用哪一组角色及共同工况",
            "existing_node_sufficient": False, "existing_node_assessment": "原文描述组合适用性，未描述单次操作或独立规则",
        },
        "evidence": [evidence], "derivation_type": "inferred",
    }
    out["hyperedge_candidates"] = [edge]
    return out


@pytest.mark.parametrize("case", SCENARIOS, ids=["汽车热管理", "机械加工", "装配检测"])
def test_multiple_element_roles_and_observed_parameters(tmp_path, case):
    chunk, index = inputs(tmp_path, case[1])
    client = MockLLMClient(lambda system, user: json.dumps(make_case(json.loads(user), case)))
    result = OntologyIdentifier(client).identify(chunk, PROFILE, index)
    assert result.status == "completed", result.error
    edge = result.result.hyperedge_candidates[0]
    kinds = {item.candidate_id: item.element_type for item in result.result.ontology_candidates}
    assert len({kinds[item.concept_ref.root] for item in edge.participant_candidates}) >= 2
    parameter = edge.parameter_candidates[0]
    assert parameter.owner_participant_id == case[3] and parameter.observed_value.value == case[4]
    assert parameter.attribute_ref.root == result.id_mapping["parameter"]
    assert "element_type" not in edge.model_dump()
    assert edge.review_status == "pending"


def test_shared_role_needs_participant_and_no_enforced_cardinality(tmp_path):
    chunk, index = inputs(tmp_path, SCENARIOS[0][1])

    def responder(system, user):
        payload = make_case(json.loads(user), SCENARIOS[0])
        edge = payload["hyperedge_candidates"][0]
        duplicate = deepcopy(edge["participant_candidates"][0])
        duplicate["participant_id"] = "pump2"
        edge["participant_candidates"].append(duplicate)
        edge["parameter_candidates"][0].pop("owner_participant_id")
        with pytest.raises(ValidationError, match="required for a shared role"):
            HyperedgeCandidate.model_validate(edge)
        edge["parameter_candidates"][0]["owner_participant_id"] = "pump2"
        HyperedgeCandidate.model_validate(edge)
        duplicate["min_participants"] = 2
        with pytest.raises(ValidationError, match="Extra inputs"):
            HyperedgeCandidate.model_validate(edge)
        duplicate.pop("min_participants")
        return json.dumps(payload)

    assert OntologyIdentifier(MockLLMClient(responder)).identify(chunk, PROFILE, index).status == "completed"


def test_disconnected_facts_fail_joint_evidence_and_action_can_be_reused(tmp_path):
    chunk, index = inputs(tmp_path, "水泵启动。\n\n散热器尺寸另见附件。")

    def responder(system, user):
        data = json.loads(user)
        out = make_case(data, SCENARIOS[0])
        edge = out["hyperedge_candidates"][0]
        first, second = [proof(data, item) for item in data["evidence_catalog"]]
        edge["evidence"] = [first, second]
        edge["participant_candidates"] = edge["participant_candidates"][:2]
        edge["participant_candidates"][0]["evidence"] = [first]
        edge["participant_candidates"][1]["evidence"] = [second]
        if "repair_feedback" in data:
            assert "缺少共同" in data["repair_feedback"]
            out = response(data)
            out["ontology_candidates"] = [candidate("startup", "Action", "启动水泵", first)]
            out["reuse_candidates"] = [{"concept_ref": "startup", "reason": "启动动作已表达该关联",
                                        "evidence": [first], "derivation_type": "inferred"}]
        return json.dumps(out)

    result = OntologyIdentifier(MockLLMClient(responder), IdentificationConfig(repair_retries=1)).identify(chunk, PROFILE, index)
    assert result.status == "completed"
    assert not result.result.hyperedge_candidates
    assert result.result.reuse_candidates[0].concept_ref.root == result.id_mapping["startup"]
