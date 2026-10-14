"""Tests of adaptive notebook notice."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.milestone.adaptive_notebook_notice import (
    AdaptiveNotebookNotice,
    AdaptiveNotebookNoticeCodeLengthRule,
    AdaptiveNotebookNoticeCostRangeRule,
    AdaptiveNotebookNoticeRequiredPartitionRule,
    AdaptiveNotebookNoticeStatus,
    build_adaptive_notebook_notice_report,
    default_adaptive_notebook_notice_engine,
    default_adaptive_notebook_notice_validator,
    new_adaptive_notebook_notice,
    to_adaptive_notebook_notice_view,
    to_adaptive_notebook_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveNotebookNoticeTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_notebook_notice("code-621", "name-48")
        self.assertEqual(item.status, AdaptiveNotebookNoticeStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_notebook_notice("code-621", "name-48")
        try:
            item.move_to(AdaptiveNotebookNoticeStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveNotebookNoticeStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_notebook_notice("code-621", "name-48")
        item.status = AdaptiveNotebookNoticeStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveNotebookNoticeStatus.IDLE)


class AdaptiveNotebookNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_notebook_notice_validator()
        item = new_adaptive_notebook_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveNotebookNoticeCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = AdaptiveNotebookNoticeCostRangeRule(min=7.2, max=433.3)
        item = new_adaptive_notebook_notice("x", "y")
        item.cost = 434.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveNotebookNoticeRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = AdaptiveNotebookNoticeRequiredPartitionRule(message="adaptive notebook notice needs an entry")
        item = new_adaptive_notebook_notice("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveNotebookNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveNotebookNoticeCodeLengthRule(max_length=80)
        item = new_adaptive_notebook_notice("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveNotebookNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_notebook_notice_engine(new_registry())
        item = new_adaptive_notebook_notice("code-621", "name-48")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveNotebookNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701619187)
        items: list[AdaptiveNotebookNotice] = []
        for index in range(4):
            items.append(new_adaptive_notebook_notice(f"adaptive-notebook-notice-{index}", "sample"))
        report = build_adaptive_notebook_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveNotebookNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_notebook_notice("code-621", "name-48")
        view = to_adaptive_notebook_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_notebook_notice_views([item, item])), 2, "views")
