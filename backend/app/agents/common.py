from __future__ import annotations

from typing import Any

from ..services.untrusted import is_suspicious, wrap


def prose_is_safe(obj: Any) -> bool:
    """Model-written prose must not contain instruction-like text (defence against injection laundering)."""
    if isinstance(obj, str):
        return not is_suspicious(obj)
    if isinstance(obj, dict):
        return all(prose_is_safe(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return all(prose_is_safe(v) for v in obj)
    return True


def excerpts_block(items: list[tuple[str, str]], label: str = "customer_records", limit: int = 12) -> str:
    return wrap("\n".join(f"[{i}] {t[:240]}" for i, t in items[:limit]), label)
