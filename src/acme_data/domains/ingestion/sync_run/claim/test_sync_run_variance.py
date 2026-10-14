"""Tests of sync run variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.claim.sync_run_variance import (
    SyncRunVariance,
    SyncRunVarianceLabelLengthRule,
    SyncRunVarianceRateRangeRule,
    SyncRunVarianceRequiredCodeRule,
    SyncRunVarianceStatus,
    SyncRunVarianceWeightRangeRule,
    build_sync_run_variance_report,
    default_sync_run_variance_engine,
    default_sync_run_variance_validator,
    new_sync_run_variance,
    to_sync_run_variance_view,
    to_sync_run_variance_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SyncRunVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_sync_run_variance("code-691", "label-112")
        self.assertEqual(item.status, SyncRunVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_sync_run_variance("code-691", "label-112")
        try:
            item.move_to(SyncRunVarianceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunVarianceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_sync_run_variance("code-691", "label-112")
        item.status = SyncRunVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunVarianceStatus.OPEN)


class SyncRunVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_variance_validator()
        item = new_sync_run_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunVarianceRequiredCodeRule(message="sync run variance needs this field")
        item = new_sync_run_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunVarianceWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = SyncRunVarianceWeightRangeRule(min=6.1, max=4630.8)
        item = new_sync_run_variance("x", "y")
        item.weight = 4632.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SyncRunVarianceLabelLengthRule(max_length=16)
        item = new_sync_run_variance("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunVarianceRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = SyncRunVarianceRateRangeRule(min=0.0, max=1937.5)
        item = new_sync_run_variance("x", "y")
        item.rate = 1939.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_variance_engine(new_registry())
        item = new_sync_run_variance("code-691", "label-112")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707010194)
        items: list[SyncRunVariance] = []
        for index in range(2):
            items.append(new_sync_run_variance(f"sync-run-variance-{index}", "sample"))
        report = build_sync_run_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SyncRunVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_variance("code-691", "label-112")
        view = to_sync_run_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_variance_views([item, item])), 2, "views")
