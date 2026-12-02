"""AG-UI Protocol v1.0 integration backed by official ``ag-ui-protocol`` and ``jsonpatch``.

Uses ``ag_ui.core`` Pydantic event models, ``ag_ui.encoder.EventEncoder`` SSE
wire serialization, and RFC 6902 ``jsonpatch`` diff/apply operations instead of
custom protocol or patch implementations.
"""

from __future__ import annotations

import copy
import json
import time
from typing import Any, Dict, List, Union

from ag_ui.core import (
    PROTOCOL_VERSION,
    ActivityDeltaEvent,
    ActivitySnapshotEvent,
    AgentCapabilities,
    BaseEvent,
    CustomEvent,
    EventType,
    HumanInTheLoopCapabilities,
    Interrupt,
    ResumeEntry,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedCancelledOutcome,
    RunFinishedEvent,
    RunFinishedInterruptOutcome,
    RunFinishedSuccessOutcome,
    RunStartedEvent,
    StateCapabilities,
    StateDeltaEvent,
    StateSnapshotEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
    ToolsCapabilities,
)
from ag_ui.encoder import EventEncoder
import jsonpatch
import jsonpointer

_ENCODER = EventEncoder()

__all__ = [
    "PROTOCOL_VERSION",
    "ActivityDeltaEvent",
    "ActivitySnapshotEvent",
    "AgentCapabilities",
    "BaseEvent",
    "CustomEvent",
    "EventEncoder",
    "EventType",
    "HumanInTheLoopCapabilities",
    "Interrupt",
    "ResumeEntry",
    "RunAgentInput",
    "RunErrorEvent",
    "RunFinishedCancelledOutcome",
    "RunFinishedEvent",
    "RunFinishedInterruptOutcome",
    "RunFinishedSuccessOutcome",
    "RunStartedEvent",
    "StateCapabilities",
    "StateDeltaEvent",
    "StateSnapshotEvent",
    "ToolCallArgsEvent",
    "ToolCallEndEvent",
    "ToolCallResultEvent",
    "ToolCallStartEvent",
    "ToolsCapabilities",
    "apply_json_patch",
    "build_capabilities",
    "encode_event_json",
    "format_sse",
    "json_patch_diff",
    "now_ms",
]


def now_ms() -> int:
    return int(time.time() * 1000)


def json_patch_diff(prev: Any, curr: Any) -> List[Dict[str, Any]]:
    """Compute an RFC 6902 JSON Patch transforming ``prev`` into ``curr`` via ``jsonpatch``."""
    return copy.deepcopy(jsonpatch.make_patch(prev, curr).patch)


def apply_json_patch(doc: Any, ops: List[Dict[str, Any]]) -> Any:
    """Apply RFC 6902 ``ops`` to ``doc`` without mutating ``doc`` via ``jsonpatch``."""
    try:
        return jsonpatch.apply_patch(copy.deepcopy(doc), ops, in_place=False)
    except (jsonpatch.JsonPatchException, jsonpointer.JsonPointerException, KeyError, IndexError, TypeError) as exc:
        raise ValueError(str(exc)) from exc


def format_sse(event: Union[BaseEvent, Dict[str, Any]]) -> str:
    """Encode a typed ``ag_ui.core.BaseEvent`` (or compatible dict) into an SSE ``data:`` frame."""
    if isinstance(event, BaseEvent):
        return _ENCODER.encode(event)
    return f"data: {json.dumps(event, separators=(',', ':'))}\n\n"


def encode_event_json(event: Union[BaseEvent, Dict[str, Any]]) -> Dict[str, Any]:
    """Serialize a typed ``ag_ui.core.BaseEvent`` into its canonical wire dict."""
    if isinstance(event, BaseEvent):
        return event.model_dump(mode="json", by_alias=True, exclude_none=True)
    return dict(event)


def build_capabilities() -> AgentCapabilities:
    """Return U-Chrom's official AG-UI 1.0 ``AgentCapabilities`` declaration."""
    return AgentCapabilities(
        state=StateCapabilities(snapshots=True, deltas=True),
        tools=ToolsCapabilities(supported=True),
        human_in_the_loop=HumanInTheLoopCapabilities(
            supported=True,
            approvals=True,
            interventions=True,
            feedback=True,
            interrupts=True,
            approve_with_edits=True,
        ),
        custom={
            "protocolVersion": PROTOCOL_VERSION,
            "visualAnnotations": True,
            "triageQueue": True,
            "qcGate": True,
            "ephemeralOverlays": True,
        },
    )
