"""Command streamingctl runs streaming's jobs against sample data."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from acme_data.domains.streaming.partition_plan.quota.partition_plan_profile import (
    build_partition_plan_profile_report,
    new_memory_partition_plan_profile_store,
    new_partition_plan_profile,
    new_partition_plan_profile_service,
)
from acme_data.kit.clock import system


def main() -> None:
    clock = system()
    def _run_partition_plan_profile() -> bool:
        store = new_memory_partition_plan_profile_store()
        for index in range(10):
            store.save(
                new_partition_plan_profile(f"partition-plan-profile-{index}", f"Sample partition plan profile {index}"),
            )
        flow = new_partition_plan_profile_service(store, clock)
        try:
            flow.start("partition-plan-profile-0")
        except ValueError:
            return False
        items = store.list()
        report = build_partition_plan_profile_report("Partition Plan Profile", items, clock)
        print(report.render())
        return flow.sweep(int(time.time())) >= 0

    commands = {"partition-plan-profile": _run_partition_plan_profile}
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
