"""Command semanticctl runs semantic's jobs against sample data."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from acme_data.domains.semantic.dimension.rollup.dimension_rollup import (
    build_dimension_rollup_report,
    new_dimension_rollup,
    new_dimension_rollup_service,
    new_memory_dimension_rollup_store,
)
from acme_data.kit.clock import system


def main() -> None:
    clock = system()
    def _run_dimension_rollup() -> bool:
        store = new_memory_dimension_rollup_store()
        for index in range(6):
            store.save(new_dimension_rollup(f"dimension-rollup-{index}", f"Sample dimension rollup {index}"))
        flow = new_dimension_rollup_service(store, clock)
        try:
            flow.advance("dimension-rollup-0")
        except ValueError:
            return False
        items = store.list()
        report = build_dimension_rollup_report("Dimension Rollup", items, clock)
        print(report.render())
        return flow.sweep(int(time.time())) >= 0

    commands = {"dimension-rollup": _run_dimension_rollup}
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
