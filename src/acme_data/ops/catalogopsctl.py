"""Command catalogopsctl runs catalogops's jobs against sample data."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from acme_data.domains.catalogops.classification.checkpoint.classification_quota import (
    build_classification_quota_report,
    new_classification_quota,
    new_classification_quota_desk,
    new_memory_classification_quota_store,
)
from acme_data.domains.catalogops.glossary_term.draft.glossary_term_request import (
    build_glossary_term_request_report,
    new_glossary_term_request,
    new_glossary_term_request_workflow,
    new_memory_glossary_term_request_store,
)
from acme_data.domains.catalogops.steward.allocation.steward_milestone import (
    build_steward_milestone_report,
    new_memory_steward_milestone_store,
    new_steward_milestone,
    new_steward_milestone_manager,
)
from acme_data.kit.clock import system


def main() -> None:
    clock = system()
    def _run_glossary_term_request() -> bool:
        store = new_memory_glossary_term_request_store()
        for index in range(4):
            store.save(
                new_glossary_term_request(f"glossary-term-request-{index}", f"Sample glossary term request {index}"),
            )
        flow = new_glossary_term_request_workflow(store, clock)
        try:
            flow.start("glossary-term-request-0")
        except ValueError:
            return False
        items = store.list()
        report = build_glossary_term_request_report("Glossary Term Request", items, clock)
        print(report.render())
        return flow.scan(int(time.time())) >= 0

    def _run_steward_milestone() -> bool:
        store = new_memory_steward_milestone_store()
        for index in range(10):
            store.save(new_steward_milestone(f"steward-milestone-{index}", f"Sample steward milestone {index}"))
        flow = new_steward_milestone_manager(store, clock)
        try:
            flow.advance("steward-milestone-0")
        except ValueError:
            return False
        items = store.list()
        report = build_steward_milestone_report("Steward Milestone", items, clock)
        print(report.render())
        return flow.sweep(int(time.time())) >= 0

    def _run_classification_quota() -> bool:
        store = new_memory_classification_quota_store()
        for index in range(12):
            store.save(
                new_classification_quota(f"classification-quota-{index}", f"Sample classification quota {index}"),
            )
        flow = new_classification_quota_desk(store, clock)
        try:
            flow.submit("classification-quota-0")
        except ValueError:
            return False
        items = store.list()
        report = build_classification_quota_report("Classification Quota", items, clock)
        print(report.render())
        return flow.scan(int(time.time())) >= 0

    commands = {
        "glossary-term-request": _run_glossary_term_request,
        "steward-milestone": _run_steward_milestone,
        "classification-quota": _run_classification_quota,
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
