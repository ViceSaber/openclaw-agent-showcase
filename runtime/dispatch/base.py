from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DispatchResult:
    ok: bool
    dispatch_result: str
    notify_result: str = "not_applicable"
    error: str = ""

    def succeeded(self) -> bool:
        return self.ok

    def failure_detail(self) -> str:
        return self.error or self.dispatch_result


def load_bot_token(_account: str) -> str:
    """Channel integration is deliberately absent from the public showcase."""
    return ""


def load_chat_id(_account: str) -> str:
    """Channel integration is deliberately absent from the public showcase."""
    return ""
