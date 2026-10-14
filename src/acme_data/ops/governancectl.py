"""Command governancectl runs governance's jobs against sample data."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from acme_data.domains.governance.access_request.rule.access_request_rule import (
    build_access_request_rule_report,
    new_access_request_rule,
    new_access_request_rule_coordinator,
    new_memory_access_request_rule_store,
)
from acme_data.kit.clock import system


def main() -> None:
    clock = system()
    def _run_access_request_rule() -> bool:
        store = new_memory_access_request_rule_store()
        for index in range(11):
            store.save(
                new_access_request_rule(f"access-request-rule-{index}", f"Sample access request rule {index}"),
            )
        flow = new_access_request_rule_coordinator(store, clock)
        try:
            flow.submit("access-request-rule-0")
        except ValueError:
            return False
        items = store.list()
        report = build_access_request_rule_report("Access Request Rule", items, clock)
        print(report.render())
        return flow.audit(int(time.time())) >= 0

    commands = {"access-request-rule": _run_access_request_rule}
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
