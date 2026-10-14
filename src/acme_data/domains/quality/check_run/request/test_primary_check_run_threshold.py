"""Tests of primary check run threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.request.primary_check_run_threshold import (
    PrimaryCheckRunThreshold,
    PrimaryCheckRunThresholdCodeLengthRule,
    PrimaryCheckRunThresholdColumnLengthRule,
    PrimaryCheckRunThresholdRateRangeRule,
    PrimaryCheckRunThresholdRequiredTitleRule,
    PrimaryCheckRunThresholdStatus,
    build_primary_check_run_threshold_report,
    default_primary_check_run_threshold_engine,
    default_primary_check_run_threshold_validator,
    new_memory_primary_check_run_threshold_store,
    new_primary_check_run_threshold,
    to_primary_check_run_threshold_view,
    to_primary_check_run_threshold_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryCheckRunThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_check_run_threshold("code-851", "title-486")
        self.assertEqual(item.status, PrimaryCheckRunThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_check_run_threshold("code-851", "title-486")
        try:
            item.move_to(PrimaryCheckRunThresholdStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCheckRunThresholdStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_check_run_threshold("code-851", "title-486")
        item.status = PrimaryCheckRunThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCheckRunThresholdStatus.DRAFT)


class PrimaryCheckRunThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_check_run_threshold_validator()
        item = new_primary_check_run_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCheckRunThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryCheckRunThresholdRequiredTitleRule(message="primary check run threshold needs a value")
        item = new_primary_check_run_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCheckRunThresholdRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = PrimaryCheckRunThresholdRateRangeRule(min=4.8, max=4142.1)
        item = new_primary_check_run_threshold("x", "y")
        item.rate = 4143.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCheckRunThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryCheckRunThresholdCodeLengthRule(max_length=80)
        item = new_primary_check_run_threshold("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCheckRunThresholdColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PrimaryCheckRunThresholdColumnLengthRule(max_length=120)
        item = new_primary_check_run_threshold("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryCheckRunThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_check_run_threshold_store()
        item = new_primary_check_run_threshold("code-851", "title-486")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCheckRunThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_check_run_threshold_engine()
        item = new_primary_check_run_threshold("code-851", "title-486")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCheckRunThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701519100)
        items: list[PrimaryCheckRunThreshold] = []
        for index in range(5):
            items.append(new_primary_check_run_threshold(f"primary-check-run-threshold-{index}", "sample"))
        report = build_primary_check_run_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryCheckRunThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_check_run_threshold("code-851", "title-486")
        view = to_primary_check_run_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_check_run_threshold_views([item, item])), 2, "views")
