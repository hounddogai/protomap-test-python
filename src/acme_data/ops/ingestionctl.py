"""Command ingestionctl runs ingestion's jobs against sample data."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from acme_data.domains.ingestion.backfill.variance.backfill_budget import (
    build_backfill_budget_report,
    new_backfill_budget,
    new_backfill_budget_service,
    new_memory_backfill_budget_store,
)
from acme_data.domains.ingestion.connector.snapshot.connector_tier import (
    build_connector_tier_report,
    new_connector_tier,
    new_connector_tier_desk,
    new_memory_connector_tier_store,
)
from acme_data.domains.ingestion.cursor.assignment.cursor_assignment import (
    build_cursor_assignment_report,
    new_cursor_assignment,
    new_cursor_assignment_service,
    new_memory_cursor_assignment_store,
)
from acme_data.kit.clock import system
from acme_data.kit.flags import new_registry


def main() -> None:
    clock = system()
    def _run_connector_tier() -> bool:
        store = new_memory_connector_tier_store()
        for index in range(9):
            store.save(new_connector_tier(f"connector-tier-{index}", f"Sample connector tier {index}"))
        flow = new_connector_tier_desk(store, clock)
        try:
            flow.advance("connector-tier-0")
        except ValueError:
            return False
        items = store.list()
        report = build_connector_tier_report("Connector Tier", items, clock)
        print(report.render())
        return flow.review_stale(int(time.time())) >= 0

    def _run_cursor_assignment() -> bool:
        store = new_memory_cursor_assignment_store()
        for index in range(7):
            store.save(new_cursor_assignment(f"cursor-assignment-{index}", f"Sample cursor assignment {index}"))
        flow = new_cursor_assignment_service(store, clock, new_registry())
        try:
            flow.submit("cursor-assignment-0")
        except ValueError:
            return False
        items = store.list()
        report = build_cursor_assignment_report("Cursor Assignment", items, clock)
        print(report.render())
        return flow.audit(int(time.time())) >= 0

    def _run_backfill_budget() -> bool:
        store = new_memory_backfill_budget_store()
        for index in range(7):
            store.save(new_backfill_budget(f"backfill-budget-{index}", f"Sample backfill budget {index}"))
        flow = new_backfill_budget_service(store, clock, new_registry())
        try:
            flow.advance("backfill-budget-0")
        except ValueError:
            return False
        items = store.list()
        report = build_backfill_budget_report("Backfill Budget", items, clock)
        print(report.render())
        return flow.scan(int(time.time())) >= 0

    commands = {
        "connector-tier": _run_connector_tier,
        "cursor-assignment": _run_cursor_assignment,
        "backfill-budget": _run_backfill_budget,
    }
    failed = 0
    for name in sorted(commands):
        command: Callable[[], bool] = commands[name]
        if not command():
            print(f"{name} failed")
            failed += 1
    if failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
