import json

import httpx
import pytest

from document.analyzer import analyze_document
from document.parser import parse_document
from schemas.document import DomainProfile
from services.llm_client import LLMError, MockLLMClient, OpenAICompatibleClient


def mock_profile(_system, user):
    data = json.loads(user)
    sample = data["representative_text"] or data["outline"] or data["table_overview"]
    return json.dumps({
        "industry": ["工业制造"],
        "domain": ["控制", "装配"],
        "document_type": "测试文档",
        "summary": "合成全局理解结果" if sample else None,
        "business_scenarios": ["设备操作"],
        "core_topics": ["条件与控制"],
        "terminology_context": {"装配": "部件连接过程"},
        "ontology_scope": data["user_scope"] or "全部具有业务意义的文档内容",
        "uncertainties": ["这是 Mock 输出"],
        "evidence_refs": [sample[0]["evidence_id"]] if sample else [],
    })


def test_structured_profile_uses_source_and_multiple_domains(tmp_path):
    path = tmp_path / "controls.md"
    path.write_text("# 控制文件\n\n## 摘要\n\n描述控制和装配。\n\n| 参数 | 数值 |\n| --- | --- |\n| 压力 | 2 |\n", encoding="utf-8")
    document = parse_document(path)

    def inspect_input(system, user):
        value = json.loads(user)
        assert value["title"] == "控制文件"
        assert value["outline"][1]["text"] == "摘要"
        assert value["abstract"][0]["text"] == "描述控制和装配。"
        assert value["table_overview"][0]["headers"] == [["参数", "数值"]]
        assert "DomainProfile" in system
        return mock_profile(system, user)

    analysis = analyze_document(document, MockLLMClient(inspect_input))
    assert isinstance(analysis.profile, DomainProfile)
    assert analysis.profile.domain == ["控制", "装配"]
    assert analysis.profile.evidence_refs[0] in analysis.sampled_evidence_refs
    assert analysis.mode == "mock"
    assert analysis.usage is None


@pytest.mark.parametrize("output, pattern", [
    ('{"domain":"工业"}', "未通过"),
    (None, "不存在的证据"),
])
def test_invalid_model_outputs_are_rejected(tmp_path, output, pattern):
    path = tmp_path / "input.txt"
    path.write_text("工业参数", encoding="utf-8")

    def responder(system, user):
        if output is not None:
            return output
        data = json.loads(mock_profile(system, user))
        data["evidence_refs"] = ["fabricated"]
        return json.dumps(data)

    with pytest.raises(LLMError, match=pattern):
        analyze_document(parse_document(path), MockLLMClient(responder))


def test_http_adapter_retries_timeout_and_records_usage():
    attempts = []

    def response(request):
        attempts.append(request)
        if len(attempts) == 1:
            raise httpx.ReadTimeout("simulated timeout", request=request)
        if len(attempts) == 2:
            return httpx.Response(429)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "success"}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
        })

    client = OpenAICompatibleClient("model", "https://provider.invalid/v1", "test", retries=2,
                                   transport=httpx.MockTransport(response))
    completion = client.complete("system", "user")
    assert len(attempts) == 3 and attempts[0].url.path == "/v1/chat/completions"
    assert completion.text == "success" and completion.usage.total_tokens == 6


def test_http_adapter_stops_on_permanent_error():
    attempts = []

    def response(request):
        attempts.append(request)
        return httpx.Response(401, text="provider body must not leak")

    client = OpenAICompatibleClient("model", "https://provider.invalid/v1", "secret",
                                   transport=httpx.MockTransport(response))
    with pytest.raises(LLMError, match=r"HTTP 401.*1 次"):
        client.complete("system", "user", json_output=True)
    assert len(attempts) == 1
    assert json.loads(attempts[0].content)["response_format"] == {"type": "json_object"}


def test_identification_thinking_setting_applies_to_only_that_stage():
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    client = OpenAICompatibleClient("model", "https://provider.invalid/v1", "test", identification_thinking="disabled",
                                   transport=httpx.MockTransport(respond))
    client.complete_identification("system", "document")
    client.complete("system", "compare", json_output=True)
    assert requests[0]["thinking"] == {"type": "disabled"}
    assert "thinking" not in requests[1]


def test_definition_thinking_setting_applies_to_only_that_stage():
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"proposals":[]}'}}]})

    client = OpenAICompatibleClient("model", "https://provider.invalid/v1", "test", definition_thinking="disabled",
                                   transport=httpx.MockTransport(respond))
    client.complete_definition("system", "concepts")
    client.complete("system", "compare", json_output=True)
    assert requests[0]["thinking"] == {"type": "disabled"}
    assert "thinking" not in requests[1]
