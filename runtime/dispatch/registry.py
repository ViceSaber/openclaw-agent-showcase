from __future__ import annotations

import json
from typing import Callable

from runtime.dispatch.base import DispatchResult


Handler = Callable[..., DispatchResult]


def _task_dispatch(*, task_id: str, target_agent: str | None, **_: object) -> DispatchResult:
    target = target_agent or "unassigned"
    return DispatchResult(True, f"public_demo_dispatched:{task_id}:{target}")


def _notify_result(*, task_id: str, payload_json: str, **_: object) -> DispatchResult:
    payload = json.loads(payload_json or "{}")
    summary = payload.get("payload", {}).get("summary", "result ready")
    return DispatchResult(
        True,
        f"public_demo_result_ready:{task_id}",
        f"local_only:{summary}",
    )


def _notify_failure(*, task_id: str, **_: object) -> DispatchResult:
    return DispatchResult(True, f"public_demo_failure_recorded:{task_id}", "local_only")


HANDLERS: dict[str, Handler] = {
    "task_dispatch": _task_dispatch,
    "notify_user_result_ready": _notify_result,
    "notify_failure": _notify_failure,
}


def resolve(action_type: str) -> Handler:
    try:
        return HANDLERS[action_type]
    except KeyError as exc:
        raise LookupError(f"unknown action type: {action_type}") from exc
