"""Provider-neutral LLM interface with an OpenAI-compatible HTTP adapter."""

import os
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from schemas.document import TokenUsage

Output = TypeVar("Output", bound=BaseModel)


class LLMError(RuntimeError):
    """A configuration, provider, or response validation failure."""


class LLMValidationError(LLMError):
    """The provider returned content that did not match the requested schema."""


@dataclass(frozen=True)
class Completion:
    text: str
    usage: TokenUsage | None = None


class LLMClient(ABC):
    mode: Literal["mock", "api"]
    model: str

    @abstractmethod
    def complete(self, system: str, user: str, *, json_output: bool = False) -> Completion:
        pass

    def complete_identification(self, system: str, user: str) -> Completion:
        return self.complete(system, user, json_output=True)

    def complete_definition(self, system: str, user: str) -> Completion:
        return self.complete(system, user, json_output=True)

    def complete_structured(self, system: str, user: str, schema: type[Output]) -> tuple[Output, TokenUsage | None]:
        response = self.complete(system, user, json_output=True)
        return self.validate_completion(response, schema), response.usage

    @staticmethod
    def validate_completion(response: Completion, schema: type[Output]) -> Output:
        try:
            return schema.model_validate_json(response.text)
        except ValidationError as error:
            fields = ", ".join(".".join(map(str, item["loc"])) or "JSON" for item in error.errors())
            raise LLMValidationError(f"模型输出未通过 {schema.__name__} 校验：{fields}") from None


class MockLLMClient(LLMClient):
    mode = "mock"
    model = "mock"

    def __init__(self, responder: Callable[[str, str], str]):
        self.responder = responder

    def complete(self, system: str, user: str, *, json_output: bool = False) -> Completion:
        return Completion(self.responder(system, user))


class OpenAICompatibleClient(LLMClient):
    mode = "api"

    def __init__(self, model: str, base_url: str, api_key: str, *, timeout: float = 45,
                 retries: int = 2, transport: httpx.BaseTransport | None = None, json_mode: bool = True,
                 identification_thinking: Literal["enabled", "disabled"] | None = None,
                 definition_thinking: Literal["enabled", "disabled"] | None = None):
        if not model.strip() or not base_url.strip() or timeout <= 0 or not 0 <= retries <= 5:
            raise LLMError("模型配置无效，timeout 必须为正数，retries 允许 0 到 5")
        if identification_thinking not in {None, "enabled", "disabled"}:
            raise LLMError("ONTOLOGY_LLM_IDENTIFICATION_THINKING 允许 enabled、disabled 或留空")
        if definition_thinking not in {None, "enabled", "disabled"}:
            raise LLMError("ONTOLOGY_LLM_DEFINITION_THINKING 允许 enabled、disabled 或留空")
        self.model = model
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.timeout = timeout
        self.retries = retries
        self.transport = transport
        self.json_mode = json_mode
        self.identification_thinking = identification_thinking
        self.definition_thinking = definition_thinking

    @classmethod
    def from_env(cls):
        required = ["ONTOLOGY_LLM_MODEL", "ONTOLOGY_LLM_BASE_URL", "ONTOLOGY_LLM_API_KEY"]
        variables = [os.getenv(name, "") for name in required]
        missing = [name for name, value in zip(required, variables) if not value.strip()]
        if missing:
            raise LLMError("缺少模型配置 " + ", ".join(missing))
        try:
            timeout = float(os.getenv("ONTOLOGY_LLM_TIMEOUT", "45"))
            retries = int(os.getenv("ONTOLOGY_LLM_RETRIES", "2"))
        except ValueError:
            raise LLMError("模型超时或重试环境变量格式无效") from None
        return cls(*variables, timeout=timeout, retries=retries,
                   json_mode=os.getenv("ONTOLOGY_LLM_JSON_MODE", "1") != "0",
                   identification_thinking=os.getenv("ONTOLOGY_LLM_IDENTIFICATION_THINKING", "").strip().lower() or None,
                   definition_thinking=os.getenv("ONTOLOGY_LLM_DEFINITION_THINKING", "").strip().lower() or None)

    def complete(self, system: str, user: str, *, json_output: bool = False) -> Completion:
        return self._complete(system, user, json_output=json_output)

    def complete_identification(self, system: str, user: str) -> Completion:
        if self.identification_thinking is None:
            return super().complete_identification(system, user)
        return self._complete(system, user, json_output=True, thinking=self.identification_thinking)

    def complete_definition(self, system: str, user: str) -> Completion:
        if self.definition_thinking is None:
            return super().complete_definition(system, user)
        return self._complete(system, user, json_output=True, thinking=self.definition_thinking)

    def _complete(self, system: str, user: str, *, json_output: bool, thinking: str | None = None) -> Completion:
        payload = {"model": self.model, "messages": [
            {"role": "system", "content": system}, {"role": "user", "content": user},
        ]}
        if json_output and self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        if thinking is not None:
            payload["thinking"] = {"type": thinking}
        headers = {"Authorization": f"Bearer {self.api_key}"}
        with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
            for attempt in range(self.retries + 1):
                try:
                    response = client.post(self.url, json=payload, headers=headers)
                except (httpx.TransportError, httpx.InvalidURL) as error:
                    retryable = isinstance(error, httpx.TransportError)
                    failure = f"模型 API 请求失败：{type(error).__name__}"
                else:
                    if response.is_success:
                        return self._completion(response)
                    status = response.status_code
                    retryable = status in {408, 429} or 500 <= status < 600
                    failure = f"模型 API 返回 HTTP {status}"
                if not retryable or attempt == self.retries:
                    raise LLMError(f"{failure}（尝试 {attempt + 1} 次）")
                time.sleep(0.15 * 2 ** attempt)
        raise AssertionError("attempt loop exhausted")

    @staticmethod
    def _completion(response: httpx.Response) -> Completion:
        try:
            payload = response.json()
            text = payload["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("empty model response")
            usage = payload.get("usage")
            tokens = TokenUsage(
                input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
                total_tokens=usage.get("total_tokens"),
            ) if usage else None
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise LLMError("模型 API 响应格式无效") from None
        return Completion(text, tokens)
