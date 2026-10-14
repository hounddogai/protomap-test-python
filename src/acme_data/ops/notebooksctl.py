"""Command notebooksctl runs notebooks's jobs against sample data."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from acme_data.domains.notebooks.cell_run.plan.cell_run_adjustment import (
    build_cell_run_adjustment_report,
    new_cell_run_adjustment,
    new_cell_run_adjustment_service,
    new_memory_cell_run_adjustment_store,
)
from acme_data.domains.notebooks.parameter.adjustment.parameter_adjustment import (
    build_parameter_adjustment_report,
    new_memory_parameter_adjustment_store,
    new_parameter_adjustment,
    new_parameter_adjustment_desk,
)
from acme_data.domains.notebooks.schedule.profile.schedule_profile import (
    build_schedule_profile_report,
    new_memory_schedule_profile_store,
    new_schedule_profile,
    new_schedule_profile_manager,
)
from acme_data.kit.clock import system


def main() -> None:
    clock = system()
    def _run_cell_run_adjustment() -> bool:
        store = new_memory_cell_run_adjustment_store()
        for index in range(8):
            store.save(
                new_cell_run_adjustment(f"cell-run-adjustment-{index}", f"Sample cell run adjustment {index}"),
            )
        flow = new_cell_run_adjustment_service(store, clock)
        try:
            flow.start("cell-run-adjustment-0")
        except ValueError:
            return False
        items = store.list()
        report = build_cell_run_adjustment_report("Cell Run Adjustment", items, clock)
        print(report.render())
        return flow.review_stale(int(time.time())) >= 0

    def _run_schedule_profile() -> bool:
        store = new_memory_schedule_profile_store()
        for index in range(7):
            store.save(new_schedule_profile(f"schedule-profile-{index}", f"Sample schedule profile {index}"))
        flow = new_schedule_profile_manager(store, clock)
        try:
            flow.start("schedule-profile-0")
        except ValueError:
            return False
        items = store.list()
        report = build_schedule_profile_report("Schedule Profile", items, clock)
        print(report.render())
        return flow.review_stale(int(time.time())) >= 0

    def _run_parameter_adjustment() -> bool:
        store = new_memory_parameter_adjustment_store()
        for index in range(8):
            store.save(
                new_parameter_adjustment(f"parameter-adjustment-{index}", f"Sample parameter adjustment {index}"),
            )
        flow = new_parameter_adjustment_desk(store, clock)
        try:
            flow.start("parameter-adjustment-0")
        except ValueError:
            return False
        items = store.list()
        report = build_parameter_adjustment_report("Parameter Adjustment", items, clock)
        print(report.render())
        return flow.audit(int(time.time())) >= 0

    commands = {
        "cell-run-adjustment": _run_cell_run_adjustment,
        "schedule-profile": _run_schedule_profile,
        "parameter-adjustment": _run_parameter_adjustment,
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
