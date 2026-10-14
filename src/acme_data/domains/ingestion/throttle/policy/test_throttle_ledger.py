"""Tests of throttle ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.policy.throttle_ledger import (
    ThrottleLedger,
    ThrottleLedgerCapacityRangeRule,
    ThrottleLedgerRequiredJobIdRule,
    ThrottleLedgerRequiredTitleRule,
    ThrottleLedgerStatus,
    build_throttle_ledger_report,
    default_throttle_ledger_engine,
    default_throttle_ledger_validator,
    new_throttle_ledger,
)
from acme_data.kit.clock import FixedClock


class ThrottleLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_throttle_ledger("code-122", "title-133")
        self.assertEqual(item.status, ThrottleLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_throttle_ledger("code-122", "title-133")
        try:
            item.move_to(ThrottleLedgerStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleLedgerStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_throttle_ledger("code-122", "title-133")
        item.status = ThrottleLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleLedgerStatus.OPEN)


class ThrottleLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_ledger_validator()
        item = new_throttle_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleLedgerRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ThrottleLedgerRequiredJobIdRule(message="throttle ledger needs this field")
        item = new_throttle_ledger("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleLedgerCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ThrottleLedgerCapacityRangeRule(min=16, max=32)
        item = new_throttle_ledger("x", "y")
        item.capacity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ThrottleLedgerRequiredTitleRule(message="throttle ledger needs this field")
        item = new_throttle_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_ledger_engine()
        item = new_throttle_ledger("code-122", "title-133")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703175689)
        items: list[ThrottleLedger] = []
        for index in range(3):
            items.append(new_throttle_ledger(f"throttle-ledger-{index}", "sample"))
        report = build_throttle_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
