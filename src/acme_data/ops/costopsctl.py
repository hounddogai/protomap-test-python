"""Command costopsctl runs costops's jobs against sample data."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from acme_data.domains.costops.budget.variance.budget_override import (
    build_budget_override_report,
    new_budget_override,
    new_budget_override_desk,
    new_memory_budget_override_store,
)
from acme_data.domains.costops.chargeback.exception.chargeback_forecast import (
    build_chargeback_forecast_report,
    new_chargeback_forecast,
    new_chargeback_forecast_coordinator,
    new_memory_chargeback_forecast_store,
)
from acme_data.domains.costops.warehouse_credit.notice.warehouse_credit_entry import (
    build_warehouse_credit_entry_report,
    new_memory_warehouse_credit_entry_store,
    new_warehouse_credit_entry,
    new_warehouse_credit_entry_manager,
)
from acme_data.kit.clock import system


def main() -> None:
    clock = system()
    def _run_warehouse_credit_entry() -> bool:
        store = new_memory_warehouse_credit_entry_store()
        for index in range(8):
            store.save(
                new_warehouse_credit_entry(f"warehouse-credit-entry-{index}", f"Sample warehouse credit entry {index}"),
            )
        flow = new_warehouse_credit_entry_manager(store, clock)
        try:
            flow.advance("warehouse-credit-entry-0")
        except ValueError:
            return False
        items = store.list()
        report = build_warehouse_credit_entry_report("Warehouse Credit Entry", items, clock)
        print(report.render())
        return flow.audit(int(time.time())) >= 0

    def _run_budget_override() -> bool:
        store = new_memory_budget_override_store()
        for index in range(10):
            store.save(new_budget_override(f"budget-override-{index}", f"Sample budget override {index}"))
        flow = new_budget_override_desk(store, clock)
        try:
            flow.open("budget-override-0")
        except ValueError:
            return False
        items = store.list()
        report = build_budget_override_report("Budget Override", items, clock)
        print(report.render())
        return flow.audit(int(time.time())) >= 0

    def _run_chargeback_forecast() -> bool:
        store = new_memory_chargeback_forecast_store()
        for index in range(8):
            store.save(
                new_chargeback_forecast(f"chargeback-forecast-{index}", f"Sample chargeback forecast {index}"),
            )
        flow = new_chargeback_forecast_coordinator(store, clock)
        try:
            flow.advance("chargeback-forecast-0")
        except ValueError:
            return False
        items = store.list()
        report = build_chargeback_forecast_report("Chargeback Forecast", items, clock)
        print(report.render())
        return flow.audit(int(time.time())) >= 0

    commands = {
        "warehouse-credit-entry": _run_warehouse_credit_entry,
        "budget-override": _run_budget_override,
        "chargeback-forecast": _run_chargeback_forecast,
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
