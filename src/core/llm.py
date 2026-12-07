"""LLM access through LiteLLM: structured output, retry on bad JSON, usage + budget per incident."""

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import litellm
from pydantic import BaseModel, ValidationError

from core.config import settings

T = TypeVar("T", bound=BaseModel)


class BudgetExceeded(Exception):
    """The incident used up its token budget; stop spending and hand it to a human."""


class LLMOutputError(Exception):
    """The model did not return valid structured output, even after a retry."""


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    cost_unknown: bool = False

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def _default_cost(resp: Any) -> float:
    return float(litellm.completion_cost(completion_response=resp))


class LLM:
    def __init__(
        self,
        model: str,
        cheap_model: str | None = None,
        *,
        api_key: str | None = None,
        api_base: str | None = None,
        max_output_tokens: int = 1500,
        token_budget: int = 60_000,
        timeout: int = 60,
        completion: Callable[..., Any] | None = None,
        cost_fn: Callable[[Any], float] | None = None,
    ) -> None:
        self.model, self.cheap_model = model, cheap_model or model
        self.api_key, self.api_base = api_key, api_base
        self.max_output_tokens, self.token_budget, self.timeout = (
            max_output_tokens,
            token_budget,
            timeout,
        )
        self._completion = completion or litellm.completion
        self._cost_fn = cost_fn or _default_cost
        self._usage: dict[str, Usage] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_settings(cls) -> "LLM":
        return cls(
            settings.llm_model,
            settings.llm_model_cheap,
            api_key=settings.llm_api_key,
            api_base=settings.llm_api_base,
            max_output_tokens=settings.llm_max_output_tokens,
            token_budget=settings.llm_token_budget_per_incident,
            timeout=settings.llm_timeout_seconds,
        )

    def usage(self, incident_id: str) -> Usage:
        with self._lock:
            return self._usage.setdefault(incident_id, Usage())

    def _record(self, incident_id: str, resp: Any, seconds: float) -> None:
        u = getattr(resp, "usage", None)
        with self._lock:
            tot = self._usage.setdefault(incident_id, Usage())
            tot.calls += 1
            tot.seconds += seconds
            tot.prompt_tokens += int(getattr(u, "prompt_tokens", 0) or 0)
            tot.completion_tokens += int(getattr(u, "completion_tokens", 0) or 0)
            try:
                tot.cost_usd += self._cost_fn(resp)
            except Exception:  # noqa: BLE001  unknown model pricing must not break the run
                tot.cost_unknown = True

    def structured(
        self,
        schema: type[T],
        *,
        system: str,
        user: str,
        incident_id: str,
        step: str,
        tier: str = "strong",
        prompt_version: str = "",
        agent: str = "",
    ) -> T:
        if self.usage(incident_id).total_tokens >= self.token_budget:
            raise BudgetExceeded(
                f"{incident_id} used {self.usage(incident_id).total_tokens} tokens"
            )
        schema_hint = json.dumps(schema.model_json_schema())
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": f"{system}\n\nReply with JSON only, matching this schema:\n{schema_hint}",
            },
            {"role": "user", "content": user},
        ]
        last_error = ""
        for attempt in range(2):
            t0 = time.perf_counter()
            resp = self._completion(
                model=self.cheap_model if tier == "cheap" else self.model,
                messages=messages,
                response_format={"type": "json_object"},
                max_tokens=self.max_output_tokens,
                timeout=self.timeout,
                api_key=self.api_key,
                api_base=self.api_base,
                metadata={
                    "trace_id": incident_id,
                    "generation_name": step,
                    "tags": [step, f"prompt:{prompt_version}"]
                    + ([f"agent:{agent}"] if agent else []),
                    "agent": agent or "single",
                    "prompt_version": prompt_version,
                },
            )
            self._record(incident_id, resp, time.perf_counter() - t0)
            content = resp.choices[0].message.content or ""
            try:
                return schema.model_validate_json(
                    re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
                )
            except (ValidationError, ValueError) as e:
                last_error = str(e)
                messages += [
                    {"role": "assistant", "content": content},
                    {
                        "role": "user",
                        "content": f"That was invalid: {last_error[:500]}\nReturn only valid JSON.",
                    },
                ]
        raise LLMOutputError(f"{step}: invalid output after retry: {last_error[:300]}")
