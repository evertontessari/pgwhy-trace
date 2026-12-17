from datetime import datetime, timezone

from pgwhy.render import Event, render_mermaid, render_tree


def event(
    event_id: int,
    parent_event_id: int | None,
    *,
    table: str = "orders",
    transaction: str = "100",
    old: dict | None = None,
    new: dict | None = None,
    context: list[dict] | None = None,
    application: str | None = "api",
    occurred_at: datetime | None = None,
) -> Event:
    return Event(
        event_id=event_id,
        parent_event_id=parent_event_id,
        transaction_id=transaction,
        schema_name="public",
        table_name=table,
        operation="UPDATE",
        old_key={"id": 4812},
        new_key={"id": 4812},
        old_data=old or {},
        new_data=new or {},
        database_user="app",
        session_user="app",
        application_name=application,
        query_text=None,
        trigger_depth=1,
        trigger_context=context or [],
        occurred_at=occurred_at or datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_tree_includes_nested_trigger_candidate_and_state_transition() -> None:
    parent = event(1, None, old={"status": "pending"}, new={"status": "approved"})
    child = event(
        2,
        1,
        table="inventory",
        old={"stock": 0},
        new={"stock": -1},
        context=[
            {"event_id": 1, "candidate_triggers": ["trg_reduce_stock"]},
            {"event_id": 2, "candidate_triggers": []},
        ],
    )

    output = render_tree([child, parent], "status")

    assert "status: \"pending\" -> \"approved\"" in output
    assert "inventory UPDATE: stock: 0 -> -1" in output
    assert "probable trigger candidate(s) on parent: trg_reduce_stock" in output


def test_cross_transaction_correlation_is_explicitly_probable() -> None:
    earlier = event(
        1,
        None,
        old={"status": "pending"},
        new={"status": "approved"},
        occurred_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    later = event(
        2,
        None,
        transaction="101",
        old={"status": "approved"},
        new={"status": "cancelled"},
        occurred_at=datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc),
    )

    output = render_tree([earlier, later], "status")
    mermaid = render_mermaid([earlier, later], "status")

    assert "[PROBABLE cross-transaction correlation]" in output
    assert 'e1 -. "probable" .-> e2' in mermaid


def test_different_application_is_not_linked_across_transactions() -> None:
    first = event(1, None, transaction="100")
    second = event(2, None, transaction="101", application="worker")

    output = render_tree([first, second])

    assert "[PROBABLE" not in output
