"""Command experimentationctl runs experimentation's jobs against sample data."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from acme_data.domains.experimentation.exposure.template.exposure_draft import (
    build_exposure_draft_report,
    new_exposure_draft,
    new_exposure_draft_coordinator,
    new_memory_exposure_draft_store,
)
from acme_data.kit.clock import system


def main() -> None:
    clock = system()
    def _run_exposure_draft() -> bool:
        store = new_memory_exposure_draft_store()
        for index in range(6):
            store.save(new_exposure_draft(f"exposure-draft-{index}", f"Sample exposure draft {index}"))
        flow = new_exposure_draft_coordinator(store, clock)
        try:
            flow.open("exposure-draft-0")
        except ValueError:
            return False
        items = store.list()
        report = build_exposure_draft_report("Exposure Draft", items, clock)
        print(report.render())
        return flow.review_stale(int(time.time())) >= 0

    commands = {"exposure-draft": _run_exposure_draft}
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
