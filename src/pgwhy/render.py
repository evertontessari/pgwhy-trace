from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Event:
    event_id: int
    parent_event_id: int | None
    transaction_id: str
    schema_name: str
    table_name: str
    operation: str
    old_key: dict[str, Any] | None
    new_key: dict[str, Any] | None
    old_data: dict[str, Any] | None
    new_data: dict[str, Any] | None
    database_user: str
    session_user: str
    application_name: str | None
    query_text: str | None
    trigger_depth: int
    trigger_context: list[dict[str, Any]]
    occurred_at: datetime


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _changes(event: Event) -> list[tuple[str, Any, Any]]:
    old = event.old_data or {}
    new = event.new_data or {}
    keys = sorted(set(old) | set(new))
    return [(key, old.get(key), new.get(key)) for key in keys if old.get(key) != new.get(key)]


def _summary(event: Event, field: str | None, show_query: bool = False) -> str:
    changes = _changes(event)
    if field is not None:
        requested = [change for change in changes if change[0] == field]
        if requested:
            changes = requested

    if changes:
        change_text = ", ".join(
            f"{name}: {_json(before)} -> {_json(after)}"
            for name, before, after in changes
        )
    else:
        change_text = event.operation.lower()

    details = (
        f"at {event.occurred_at:%H:%M:%S}, depth {event.trigger_depth}, "
        f"tx {event.transaction_id}, db user {event.database_user}, "
        f"session {event.session_user}, "
        f"app {event.application_name or 'application_name unset'}"
    )
    if show_query and event.query_text:
        details += f", query {event.query_text}"
    return f"{event.schema_name}.{event.table_name} {event.operation}: {change_text} ({details})"


def _candidate_text(event: Event) -> str | None:
    if len(event.trigger_context) < 2:
        return None
    parent = event.trigger_context[-2]
    names = parent.get("candidate_triggers") or []
    if not names:
        return "nested change observed; no user trigger candidate was recorded"
    quoted = ", ".join(str(name) for name in names)
    return f"probable trigger candidate(s) on parent: {quoted}"


def _probable_edges(events: list[Event], roots: list[int]) -> dict[int, int]:
    by_id = {event.event_id: event for event in events}
    ordered = sorted((by_id[event_id] for event_id in roots), key=lambda item: item.occurred_at)
    edges: dict[int, int] = {}

    for previous, current in zip(ordered, ordered[1:]):
        previous_keys = {json.dumps(key, sort_keys=True) for key in (previous.old_key, previous.new_key) if key}
        current_keys = {json.dumps(key, sort_keys=True) for key in (current.old_key, current.new_key) if key}
        same_application = (
            previous.application_name is not None
            and previous.application_name == current.application_name
        )
        close_in_time = abs((current.occurred_at - previous.occurred_at).total_seconds()) <= 300

        if (
            previous.transaction_id != current.transaction_id
            and previous.schema_name == current.schema_name
            and previous.table_name == current.table_name
            and same_application
            and close_in_time
            and previous_keys.intersection(current_keys)
        ):
            edges[current.event_id] = previous.event_id

    return edges


def render_tree(
    events: list[Event],
    field: str | None = None,
    show_query: bool = False,
) -> str:
    if not events:
        return "No matching history found."

    by_id = {event.event_id: event for event in events}
    children: dict[int, list[int]] = {event.event_id: [] for event in events}
    roots: list[int] = []
    for event in events:
        if event.parent_event_id in by_id:
            children[event.parent_event_id].append(event.event_id)
        else:
            roots.append(event.event_id)

    probable = _probable_edges(events, roots)
    for child_id, parent_id in probable.items():
        if child_id in roots:
            roots.remove(child_id)
            children[parent_id].append(child_id)

    lines: list[str] = []

    def visit(event_id: int, prefix: str, is_last: bool, is_probable: bool, seen: set[int]) -> None:
        if event_id in seen:
            return
        seen.add(event_id)
        event = by_id[event_id]
        branch = "└─ " if is_last else "├─ "
        label = _summary(event, field, show_query)
        if is_probable:
            label = "[PROBABLE cross-transaction correlation] " + label
        lines.append(prefix + branch + label)

        candidate = _candidate_text(event)
        if candidate:
            lines.append(prefix + ("   " if is_last else "│  ") + f"   └─ {candidate}")

        descendants = sorted(children[event_id], key=lambda item: by_id[item].occurred_at)
        next_prefix = prefix + ("   " if is_last else "│  ")
        for index, child_id in enumerate(descendants):
            visit(
                child_id,
                next_prefix,
                index == len(descendants) - 1,
                probable.get(child_id) == event_id,
                seen,
            )

    seen: set[int] = set()
    for index, event_id in enumerate(sorted(roots, key=lambda item: by_id[item].occurred_at)):
        visit(event_id, "", index == len(roots) - 1, False, seen)

    return "\n".join(lines)


def render_mermaid(
    events: list[Event],
    field: str | None = None,
    show_query: bool = False,
) -> str:
    lines = ["flowchart TD"]
    if not events:
        return "\n".join(lines)

    by_id = {event.event_id: event for event in events}
    included = set(by_id)
    for event in events:
        escaped = _summary(event, field, show_query).replace('"', "#quot;").replace("\n", " ")
        lines.append(f'  e{event.event_id}["{escaped}"]')
        if event.parent_event_id in included:
            lines.append(f"  e{event.parent_event_id} --> e{event.event_id}")

    roots = [
        event.event_id
        for event in events
        if event.parent_event_id not in included
    ]
    for child_id, parent_id in _probable_edges(events, roots).items():
        lines.append(f'  e{parent_id} -. "probable" .-> e{child_id}')

    return "\n".join(lines)
