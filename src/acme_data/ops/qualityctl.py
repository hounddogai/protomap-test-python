"""Command qualityctl runs quality's jobs against sample data."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from acme_data.domains.quality.expectation.ledger.expectation_entry import (
    build_expectation_entry_report,
    new_expectation_entry,
    new_expectation_entry_service,
    new_memory_expectation_entry_store,
)
from acme_data.kit.clock import system


def main() -> None:
    clock = system()
    def _run_expectation_entry() -> bool:
        store = new_memory_expectation_entry_store()
        for index in range(12):
            store.save(new_expectation_entry(f"expectation-entry-{index}", f"Sample expectation entry {index}"))
        flow = new_expectation_entry_service(store, clock)
        try:
            flow.open("expectation-entry-0")
        except ValueError:
            return False
        items = store.list()
        report = build_expectation_entry_report("Expectation Entry", items, clock)
        print(report.render())
        return flow.audit(int(time.time())) >= 0

    commands = {"expectation-entry": _run_expectation_entry}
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
