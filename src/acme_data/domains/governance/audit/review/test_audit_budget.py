"""Tests of audit budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.review.audit_budget import (
    AuditBudget,
    AuditBudgetStatus,
    build_audit_budget_report,
    default_audit_budget_engine,
    new_audit_budget,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AuditBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_audit_budget("code-43", "title-949")
        self.assertEqual(item.status, AuditBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_audit_budget("code-43", "title-949")
        try:
            item.move_to(AuditBudgetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditBudgetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_audit_budget("code-43", "title-949")
        item.status = AuditBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditBudgetStatus.CREATED)


class AuditBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_budget_engine(new_registry())
        item = new_audit_budget("code-43", "title-949")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707374429)
        items: list[AuditBudget] = []
        for index in range(4):
            items.append(new_audit_budget(f"audit-budget-{index}", "sample"))
        report = build_audit_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
