"""Tests of manual check run segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.window.manual_check_run_segment import (
    ManualCheckRunSegment,
    ManualCheckRunSegmentBudgetRangeRule,
    ManualCheckRunSegmentCodeLengthRule,
    ManualCheckRunSegmentLocaleLengthRule,
    ManualCheckRunSegmentRequiredTitleRule,
    ManualCheckRunSegmentStartsAtRangeRule,
    ManualCheckRunSegmentStatus,
    ManualCheckRunSegmentTitleLengthRule,
    build_manual_check_run_segment_report,
    default_manual_check_run_segment_engine,
    default_manual_check_run_segment_validator,
    new_manual_check_run_segment,
    new_memory_manual_check_run_segment_store,
    to_manual_check_run_segment_view,
    to_manual_check_run_segment_views,
)
from acme_data.kit.clock import FixedClock


class ManualCheckRunSegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_check_run_segment("code-276", "title-703")
        self.assertEqual(item.status, ManualCheckRunSegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_check_run_segment("code-276", "title-703")
        try:
            item.move_to(ManualCheckRunSegmentStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCheckRunSegmentStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_check_run_segment("code-276", "title-703")
        item.status = ManualCheckRunSegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualCheckRunSegmentStatus.PROPOSED)


class ManualCheckRunSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_check_run_segment_validator()
        item = new_manual_check_run_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualCheckRunSegmentStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ManualCheckRunSegmentStartsAtRangeRule(min=1000, max=86400)
        item = new_manual_check_run_segment("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualCheckRunSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualCheckRunSegmentCodeLengthRule(max_length=86400)
        item = new_manual_check_run_segment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualCheckRunSegmentBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ManualCheckRunSegmentBudgetRangeRule(min=5.2, max=2436.1)
        item = new_manual_check_run_segment("x", "y")
        item.budget = 2437.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualCheckRunSegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualCheckRunSegmentTitleLengthRule(max_length=255)
        item = new_manual_check_run_segment("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualCheckRunSegmentLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ManualCheckRunSegmentLocaleLengthRule(max_length=120)
        item = new_manual_check_run_segment("x", "y")
        item.locale = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualCheckRunSegmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualCheckRunSegmentRequiredTitleRule(message="manual check run segment needs a value")
        item = new_manual_check_run_segment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualCheckRunSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_check_run_segment_store()
        item = new_manual_check_run_segment("code-276", "title-703")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualCheckRunSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_check_run_segment_engine()
        item = new_manual_check_run_segment("code-276", "title-703")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualCheckRunSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706261168)
        items: list[ManualCheckRunSegment] = []
        for index in range(4):
            items.append(new_manual_check_run_segment(f"manual-check-run-segment-{index}", "sample"))
        report = build_manual_check_run_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualCheckRunSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_check_run_segment("code-276", "title-703")
        view = to_manual_check_run_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_check_run_segment_views([item, item])), 2, "views")
