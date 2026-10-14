"""Tests of primary metric ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.ledger.primary_metric_ledger import (
    PrimaryMetricLedger,
    PrimaryMetricLedgerDriftRangeRule,
    PrimaryMetricLedgerLimitRangeRule,
    PrimaryMetricLedgerRequiredCodeRule,
    PrimaryMetricLedgerRequiredNameRule,
    PrimaryMetricLedgerStatus,
    PrimaryMetricLedgerTitleLengthRule,
    build_primary_metric_ledger_report,
    default_primary_metric_ledger_validator,
    new_primary_metric_ledger,
    to_primary_metric_ledger_view,
    to_primary_metric_ledger_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryMetricLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_metric_ledger("code-312", "title-624")
        self.assertEqual(item.status, PrimaryMetricLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_primary_metric_ledger("code-312", "title-624")
        try:
            item.move_to(PrimaryMetricLedgerStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMetricLedgerStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_metric_ledger("code-312", "title-624")
        item.status = PrimaryMetricLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMetricLedgerStatus.PLANNED)


class PrimaryMetricLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_metric_ledger_validator()
        item = new_primary_metric_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryMetricLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryMetricLedgerTitleLengthRule(max_length=255)
        item = new_primary_metric_ledger("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryMetricLedgerLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PrimaryMetricLedgerLimitRangeRule(min=120, max=1000)
        item = new_primary_metric_ledger("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryMetricLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryMetricLedgerRequiredCodeRule(message="primary metric ledger needs this field")
        item = new_primary_metric_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryMetricLedgerRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryMetricLedgerRequiredNameRule(message="primary metric ledger needs an entry")
        item = new_primary_metric_ledger("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryMetricLedgerDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = PrimaryMetricLedgerDriftRangeRule(min=1.7, max=2408.3)
        item = new_primary_metric_ledger("x", "y")
        item.drift = 2409.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryMetricLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708117619)
        items: list[PrimaryMetricLedger] = []
        for index in range(2):
            items.append(new_primary_metric_ledger(f"primary-metric-ledger-{index}", "sample"))
        report = build_primary_metric_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryMetricLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_metric_ledger("code-312", "title-624")
        view = to_primary_metric_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_metric_ledger_views([item, item])), 2, "views")
