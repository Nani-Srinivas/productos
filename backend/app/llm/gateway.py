"""Model gateway: provider routing, timeouts, retries, budgets, caching and graceful degradation.

Agents never talk to a provider SDK directly. They call `gateway.structured(...)`, which returns a
validated Pydantic object. When no model is configured (LLM_PROVIDER=mock) or every provider fails,
the caller's deterministic `fallback` is used and the result is marked `degraded` so the final report
can say so. Calculations, scoring and authorization never go through this module."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

from pydantic import BaseModel, ValidationError

from ..config import settings
from ..services.untrusted import GUARD_PREAMBLE

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(Exception):
    pass


class BudgetExceeded(Exception):
    pass


@dataclass
class LLMMeta:
    provider: str = "none"
    model: str = "deterministic"
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    degraded: bool = False
    cached: bool = False
    duration_ms: int = 0


@dataclass
class BudgetTracker:
    limit_tokens: int = field(default_factory=lambda: settings.investigation_token_budget)
    used_tokens: int = 0
    cost_usd: float = 0.0

    def check(self) -> None:
        if self.used_tokens >= self.limit_tokens:
            raise BudgetExceeded(f"token budget of {self.limit_tokens} exhausted")

    def add(self, meta: LLMMeta) -> None:
        self.used_tokens += meta.input_tokens + meta.output_tokens
        self.cost_usd += meta.cost_usd


def _cost(inp: int, out: int) -> float:
    return inp / 1e6 * settings.price_input_per_mtok + out / 1e6 * settings.price_output_per_mtok


class Provider:
    name = "base"

    async def complete(self, *, system: str, user: str, model: str, schema: dict, schema_name: str, max_tokens: int) -> tuple[dict, int, int]:
        raise NotImplementedError

    def model_for(self, tier: str) -> str:
        raise NotImplementedError


class MockProvider(Provider):
    name = "mock"

    async def complete(self, **_: Any) -> tuple[dict, int, int]:
        raise LLMUnavailable("mock provider: deterministic fallbacks are used")

    def model_for(self, tier: str) -> str:
        return "mock"


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self) -> None:
        from anthropic import AsyncAnthropic

        self.client = AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=settings.llm_timeout_seconds)

    def model_for(self, tier: str) -> str:
        return settings.llm_model_fast if tier == "fast" else settings.llm_model_primary

    async def complete(self, *, system: str, user: str, model: str, schema: dict, schema_name: str, max_tokens: int):
        resp = await self.client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            tools=[{"name": schema_name, "description": "Return the structured result.", "input_schema": schema}],
            tool_choice={"type": "tool", "name": schema_name},
        )
        block = next((b for b in resp.content if getattr(b, "type", "") == "tool_use"), None)
        if block is None:
            raise ValueError("model returned no structured output")
        return dict(block.input), resp.usage.input_tokens, resp.usage.output_tokens


class OpenAIProvider(Provider):
    name = "openai"

    def __init__(self) -> None:
        from openai import AsyncOpenAI

        self.client = AsyncOpenAI(api_key=settings.openai_api_key, timeout=settings.llm_timeout_seconds)

    def model_for(self, tier: str) -> str:
        return settings.openai_model_fast if tier == "fast" else settings.openai_model_primary

    async def complete(self, *, system: str, user: str, model: str, schema: dict, schema_name: str, max_tokens: int):
        sys = f"{system}\n\nRespond with a single JSON object matching this JSON Schema:\n{json.dumps(schema)}"
        resp = await self.client.chat.completions.create(
            model=model,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
        )
        text = resp.choices[0].message.content or "{}"
        usage = resp.usage
        return json.loads(text), usage.prompt_tokens if usage else 0, usage.completion_tokens if usage else 0


def _build(name: str) -> Provider:
    if name == "anthropic" and settings.anthropic_api_key:
        return AnthropicProvider()
    if name == "openai" and settings.openai_api_key:
        return OpenAIProvider()
    return MockProvider()


class _LRU(OrderedDict):
    def __init__(self, cap: int = 512):
        super().__init__()
        self.cap = cap

    def put(self, k: str, v: Any) -> None:
        self[k] = v
        self.move_to_end(k)
        while len(self) > self.cap:
            self.popitem(last=False)


class LLMGateway:
    def __init__(self) -> None:
        self.providers: list[Provider] = []
        for n in [settings.llm_provider, settings.llm_fallback_provider]:
            if n:
                p = _build(n)
                if all(p.name != q.name for q in self.providers):
                    self.providers.append(p)
        if not self.providers:
            self.providers = [MockProvider()]
        self._cache = _LRU()
        self._failures: dict[str, tuple[int, float]] = {}

    @property
    def offline(self) -> bool:
        return all(isinstance(p, MockProvider) for p in self.providers)

    def _circuit_open(self, name: str) -> bool:
        n, ts = self._failures.get(name, (0, 0.0))
        return n >= 3 and time.time() - ts < 30

    async def structured(
        self,
        schema_cls: type[T],
        *,
        system: str,
        user: str,
        tier: str = "primary",
        budget: BudgetTracker | None = None,
        fallback: Callable[[], T] | None = None,
        max_tokens: int = 1500,
    ) -> tuple[T, LLMMeta]:
        t0 = time.time()
        full_system = f"{GUARD_PREAMBLE}\n\n{system}"
        schema = schema_cls.model_json_schema()
        last_err: Exception | None = None

        if not self.offline:
            for provider in self.providers:
                if isinstance(provider, MockProvider) or self._circuit_open(provider.name):
                    continue
                model = provider.model_for(tier)
                key = hashlib.sha256(f"{provider.name}|{model}|{full_system}|{user}".encode()).hexdigest()
                if key in self._cache:
                    return schema_cls.model_validate(self._cache[key]), LLMMeta(provider.name, model, cached=True)
                for attempt in range(settings.llm_max_retries + 1):
                    try:
                        if budget:
                            budget.check()
                        data, tin, tout = await asyncio.wait_for(
                            provider.complete(
                                system=full_system, user=user, model=model, schema=schema,
                                schema_name=schema_cls.__name__, max_tokens=max_tokens,
                            ),
                            timeout=settings.llm_timeout_seconds + 5,
                        )
                        obj = schema_cls.model_validate(data)  # schema validation = trust boundary
                        meta = LLMMeta(provider.name, model, tin, tout, _cost(tin, tout), duration_ms=int((time.time() - t0) * 1000))
                        if budget:
                            budget.add(meta)
                        self._cache.put(key, obj.model_dump())
                        self._failures.pop(provider.name, None)
                        return obj, meta
                    except BudgetExceeded:
                        raise
                    except (ValidationError, ValueError, json.JSONDecodeError) as e:
                        last_err = e
                        user = user + "\n\nYour previous output failed schema validation. Return valid JSON only."
                    except Exception as e:  # transient provider errors
                        last_err = e
                        await asyncio.sleep(min(2**attempt * 0.5, 4))
                n, _ = self._failures.get(provider.name, (0, 0.0))
                self._failures[provider.name] = (n + 1, time.time())
                log.warning("provider %s failed: %s", provider.name, last_err)

        if fallback is not None:
            return fallback(), LLMMeta("none", "deterministic-fallback", degraded=True, duration_ms=int((time.time() - t0) * 1000))
        raise LLMUnavailable(str(last_err) if last_err else "no model provider configured")


_gateway: LLMGateway | None = None


def get_gateway() -> LLMGateway:
    global _gateway
    if _gateway is None:
        _gateway = LLMGateway()
    return _gateway
