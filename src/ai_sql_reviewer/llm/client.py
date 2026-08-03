from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from ai_sql_reviewer.config import LLMConfig
from ai_sql_reviewer.security.redaction import SecretRedactor

T = TypeVar("T", bound=BaseModel)


class ModelClientError(RuntimeError):
    """Model output could not satisfy the application contract."""


@dataclass(frozen=True)
class ModelRequest:
    system_prompt: str
    user_prompt: str


class ModelClient(Protocol):
    async def generate(self, request: ModelRequest, response_model: type[T]) -> T: ...


Completion = Callable[[ModelRequest, type[BaseModel]], Awaitable[str]]


def strict_json_schema(response_model: type[BaseModel]) -> dict[str, Any]:
    schema = response_model.model_json_schema()

    def normalize(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                normalize(item)
            return
        if not isinstance(value, dict):
            return
        for item in value.values():
            normalize(item)
        properties = value.get("properties")
        if isinstance(properties, dict):
            value["required"] = list(properties)
        if value.get("type") == "object":
            value.setdefault("additionalProperties", False)
        if value.get("default") is None:
            value.pop("default", None)

    normalize(schema)
    return schema


def extract_json(text: str) -> Any:
    stripped = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", stripped, re.DOTALL | re.IGNORECASE)
    if fenced:
        stripped = fenced.group(1)
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for index, char in enumerate(stripped):
            if char not in "[{":
                continue
            try:
                value, _ = decoder.raw_decode(stripped[index:])
                return value
            except json.JSONDecodeError:
                continue
    raise ValueError("Response does not contain a JSON value")


class LiteLLMModelClient:
    def __init__(self, config: LLMConfig, completion: Completion | None = None) -> None:
        self._config = config
        self._api_key = config.api_key()
        self._redactor = SecretRedactor([self._api_key])
        self._completion = completion or self._litellm_completion

    def _error_detail(self, error: Exception) -> str:
        message = self._redactor.redact(str(error)).strip()
        return f"{type(error).__name__}: {message}" if message else type(error).__name__

    async def _litellm_completion(
        self, request: ModelRequest, response_model: type[BaseModel]
    ) -> str:
        import litellm

        litellm.suppress_debug_info = True
        response = await litellm.acompletion(
            model=self._config.model,
            messages=[
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
            api_key=self._api_key,
            api_base=self._config.api_base,
            temperature=self._config.temperature,
            timeout=self._config.timeout_seconds,
            drop_params=True,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": response_model.__name__,
                    "strict": True,
                    "schema": strict_json_schema(response_model),
                },
            },
        )
        content = response.choices[0].message.content
        if not isinstance(content, str):
            raise ModelClientError("Model returned an empty structured response")
        return content

    async def generate(self, request: ModelRequest, response_model: type[T]) -> T:
        last_error: Exception | None = None
        schema = json.dumps(strict_json_schema(response_model), ensure_ascii=False)
        base_request = ModelRequest(
            system_prompt=f"{request.system_prompt}\nResponse JSON Schema:\n{schema}",
            user_prompt=request.user_prompt,
        )
        current = base_request
        for attempt in range(self._config.max_retries + 1):
            try:
                text = await self._completion(current, response_model)
            except ModelClientError as exc:
                last_error = exc
            except Exception as exc:
                raise ModelClientError(
                    f"Model request failed: {self._error_detail(exc)}"
                ) from exc
            else:
                try:
                    return response_model.model_validate(extract_json(text))
                except Exception as exc:
                    last_error = exc
            if attempt < self._config.max_retries:
                current = ModelRequest(
                    system_prompt=base_request.system_prompt,
                    user_prompt=(
                        f"{base_request.user_prompt}\n\nThe previous response was invalid. "
                        "Return only one JSON value matching the supplied schema."
                    ),
                )
        detail = self._error_detail(last_error) if last_error is not None else "unknown error"
        raise ModelClientError(
            f"Model did not return a valid {response_model.__name__} response after "
            f"{self._config.max_retries + 1} attempts. Last error: {detail}"
        ) from last_error


class FakeModelClient:
    def __init__(self, responses: list[BaseModel | dict[str, Any]]) -> None:
        self._responses = deque(responses)
        self.requests: list[tuple[ModelRequest, type[BaseModel]]] = []

    async def generate(self, request: ModelRequest, response_model: type[T]) -> T:
        self.requests.append((request, response_model))
        if not self._responses:
            raise ModelClientError("FakeModelClient has no response configured")
        return response_model.model_validate(self._responses.popleft())
