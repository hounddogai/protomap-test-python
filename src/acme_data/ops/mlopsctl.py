"""Command mlopsctl runs mlops's jobs against sample data."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from acme_data.domains.mlops.deployment.template.deployment_template import (
    build_deployment_template_report,
    new_deployment_template,
    new_deployment_template_desk,
    new_memory_deployment_template_store,
)
from acme_data.domains.mlops.evaluation.exception.evaluation_exception import (
    build_evaluation_exception_report,
    new_evaluation_exception,
    new_evaluation_exception_service,
    new_memory_evaluation_exception_store,
)
from acme_data.kit.clock import system
from acme_data.kit.flags import new_registry


def main() -> None:
    clock = system()
    def _run_evaluation_exception() -> bool:
        store = new_memory_evaluation_exception_store()
        for index in range(11):
            store.save(
                new_evaluation_exception(f"evaluation-exception-{index}", f"Sample evaluation exception {index}"),
            )
        flow = new_evaluation_exception_service(store, clock, new_registry())
        try:
            flow.open("evaluation-exception-0")
        except ValueError:
            return False
        items = store.list()
        report = build_evaluation_exception_report("Evaluation Exception", items, clock)
        print(report.render())
        return flow.review_stale(int(time.time())) >= 0

    def _run_deployment_template() -> bool:
        store = new_memory_deployment_template_store()
        for index in range(6):
            store.save(
                new_deployment_template(f"deployment-template-{index}", f"Sample deployment template {index}"),
            )
        flow = new_deployment_template_desk(store, clock)
        try:
            flow.advance("deployment-template-0")
        except ValueError:
            return False
        items = store.list()
        report = build_deployment_template_report("Deployment Template", items, clock)
        print(report.render())
        return flow.sweep(int(time.time())) >= 0

    commands = {"evaluation-exception": _run_evaluation_exception, "deployment-template": _run_deployment_template}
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
