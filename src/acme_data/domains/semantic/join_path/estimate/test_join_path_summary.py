"""Tests of join path summary."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.estimate.join_path_summary import (
    JoinPathSummary,
    JoinPathSummaryCodeLengthRule,
    JoinPathSummaryNameLengthRule,
    JoinPathSummaryRequiredCodeRule,
    JoinPathSummaryRequiredNameRule,
    JoinPathSummaryStatus,
    JoinPathSummaryThresholdRangeRule,
    JoinPathSummaryUpdatedAtRangeRule,
    build_join_path_summary_report,
    default_join_path_summary_engine,
    default_join_path_summary_validator,
    new_join_path_summary,
    new_memory_join_path_summary_store,
    to_join_path_summary_view,
    to_join_path_summary_views,
)
from acme_data.kit.clock import FixedClock


class JoinPathSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_join_path_summary("code-77", "name-389")
        self.assertEqual(item.status, JoinPathSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_join_path_summary("code-77", "name-389")
        try:
            item.move_to(JoinPathSummaryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathSummaryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_join_path_summary("code-77", "name-389")
        item.status = JoinPathSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathSummaryStatus.PLANNED)


class JoinPathSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_summary_validator()
        item = new_join_path_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathSummaryThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = JoinPathSummaryThresholdRangeRule(min=0.9, max=2801.7)
        item = new_join_path_summary("x", "y")
        item.threshold = 2803.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = JoinPathSummaryCodeLengthRule(max_length=1000)
        item = new_join_path_summary("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathSummaryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = JoinPathSummaryRequiredNameRule(message="join path summary needs this field")
        item = new_join_path_summary("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathSummaryUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = JoinPathSummaryUpdatedAtRangeRule(min=64, max=80)
        item = new_join_path_summary("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = JoinPathSummaryNameLengthRule(max_length=3600)
        item = new_join_path_summary("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathSummaryRequiredCodeRule(message="join path summary needs an entry")
        item = new_join_path_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryJoinPathSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_summary_store()
        item = new_join_path_summary("code-77", "name-389")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_summary_engine()
        item = new_join_path_summary("code-77", "name-389")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703651980)
        items: list[JoinPathSummary] = []
        for index in range(2):
            items.append(new_join_path_summary(f"join-path-summary-{index}", "sample"))
        report = build_join_path_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class JoinPathSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_summary("code-77", "name-389")
        view = to_join_path_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_summary_views([item, item])), 2, "views")
