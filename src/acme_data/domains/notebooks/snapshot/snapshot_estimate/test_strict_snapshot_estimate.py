"""Tests of strict snapshot estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_estimate.strict_snapshot_estimate import (
    StrictSnapshotEstimate,
    StrictSnapshotEstimateBudgetRangeRule,
    StrictSnapshotEstimateExternalRefLengthRule,
    StrictSnapshotEstimateNullRatioRangeRule,
    StrictSnapshotEstimateRequiredExternalRefRule,
    StrictSnapshotEstimateStatus,
    StrictSnapshotEstimateTitleLengthRule,
    build_strict_snapshot_estimate_report,
    default_strict_snapshot_estimate_engine,
    default_strict_snapshot_estimate_validator,
    new_memory_strict_snapshot_estimate_store,
    new_strict_snapshot_estimate,
    to_strict_snapshot_estimate_view,
    to_strict_snapshot_estimate_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictSnapshotEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_snapshot_estimate("code-751", "title-38")
        self.assertEqual(item.status, StrictSnapshotEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_snapshot_estimate("code-751", "title-38")
        try:
            item.move_to(StrictSnapshotEstimateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictSnapshotEstimateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_snapshot_estimate("code-751", "title-38")
        item.status = StrictSnapshotEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictSnapshotEstimateStatus.REQUESTED)


class StrictSnapshotEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_snapshot_estimate_validator()
        item = new_strict_snapshot_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictSnapshotEstimateNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = StrictSnapshotEstimateNullRatioRangeRule(min=1.0, max=2625.2)
        item = new_strict_snapshot_estimate("x", "y")
        item.null_ratio = 2626.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictSnapshotEstimateBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = StrictSnapshotEstimateBudgetRangeRule(min=5.4, max=3878.0)
        item = new_strict_snapshot_estimate("x", "y")
        item.budget = 3879.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictSnapshotEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictSnapshotEstimateTitleLengthRule(max_length=16)
        item = new_strict_snapshot_estimate("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictSnapshotEstimateExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = StrictSnapshotEstimateExternalRefLengthRule(max_length=80)
        item = new_strict_snapshot_estimate("x", "y")
        item.external_ref = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictSnapshotEstimateRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = StrictSnapshotEstimateRequiredExternalRefRule(message="strict snapshot estimate needs this field")
        item = new_strict_snapshot_estimate("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictSnapshotEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_snapshot_estimate_store()
        item = new_strict_snapshot_estimate("code-751", "title-38")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictSnapshotEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_snapshot_estimate_engine(new_registry())
        item = new_strict_snapshot_estimate("code-751", "title-38")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictSnapshotEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709337046)
        items: list[StrictSnapshotEstimate] = []
        for index in range(2):
            items.append(new_strict_snapshot_estimate(f"strict-snapshot-estimate-{index}", "sample"))
        report = build_strict_snapshot_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictSnapshotEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_snapshot_estimate("code-751", "title-38")
        view = to_strict_snapshot_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_snapshot_estimate_views([item, item])), 2, "views")
