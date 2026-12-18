"""Instructor validation over the application's OpenAI-compatible configuration."""

import httpx
import instructor
from instructor.core import IncompleteOutputException, InstructorRetryException
from openai import APIError, OpenAI

from document.chunker import estimate_tokens
from schemas.document import TokenUsage
from schemas.identification_result import ModelAttempt
from services.llm_client import LLMError, OpenAICompatibleClient
from services.prompt_loader import log_prompt_request


def extract_structured(
    provider: OpenAICompatibleClient, *, system, user, response_model, validate_pass,
    phase, attempts, retries, max_request_tokens, chunk_id=None, prompt_files=None, config_files=(),
):
    with httpx.Client(timeout=provider.timeout, transport=provider.transport) as transport:
        sdk = OpenAI(
            base_url=provider.url.removesuffix("/chat/completions"), api_key=provider.api_key,
            timeout=provider.timeout, max_retries=provider.retries, http_client=transport,
        )
        calls = []
        budget_error = None

        def send(**kwargs):
            nonlocal budget_error
            if sum(estimate_tokens(message["content"]) for message in kwargs["messages"]) > max_request_tokens:
                budget_error = "Instructor 组装后的请求超出估算 Token 预算"
                raise LLMError(budget_error)
            attempt = ModelAttempt(phase=phase, error="Instructor 结构校验未通过")
            calls.append(attempt)
            attempts.append(attempt)
            try:
                log_prompt_request("candidate_extraction." + phase, messages=kwargs["messages"],
                                   prompt_files=prompt_files or [], config_files=config_files, chunk_id=chunk_id)
                response = sdk.chat.completions.create(**kwargs)
            except APIError as failure:
                status = getattr(failure, "status_code", None)
                attempt.error = f"模型 API HTTP {status}" if status else f"模型 API 请求失败：{type(failure).__name__}"
                raise
            if response.choices:
                attempt.raw_output = response.choices[0].message.content
            if response.usage is not None:
                attempt.usage = TokenUsage(input_tokens=response.usage.prompt_tokens,
                                           output_tokens=response.usage.completion_tokens,
                                           total_tokens=response.usage.total_tokens)
            return response

        def validate(result):
            try:
                validate_pass(result)
            except ValueError as error:
                calls[-1].error = str(error)
                raise

        extra = {}
        if provider.identification_thinking is not None:
            extra["thinking"] = {"type": provider.identification_thinking}
        # The provider supports JSON object mode. Instructor adds the response schema
        # and validates it locally, including application evidence checks on each retry.
        mode = instructor.Mode.JSON if provider.json_mode else instructor.Mode.MD_JSON
        create = instructor.patch(create=send, mode=mode)
        try:
            result = create(
                model=provider.model, response_model=response_model, context={"validate_pass": validate},
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                max_retries=retries, extra_body=extra,
            )
        except IncompleteOutputException:
            if calls:
                calls[-1].error = "模型输出被截断"
            raise LLMError(f"{phase}：模型输出被截断") from None
        except (InstructorRetryException, APIError) as failure:
            message = budget_error or (calls[-1].error if calls else type(failure).__name__)
            raise LLMError(f"{phase}：{message}") from None
        calls[-1].error = None
        return result
