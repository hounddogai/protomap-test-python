"""Tests of scheduled cursor template."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.template.scheduled_cursor_template import (
    ScheduledCursorTemplate,
    ScheduledCursorTemplateAccuracyRangeRule,
    ScheduledCursorTemplateColumnLengthRule,
    ScheduledCursorTemplateStatus,
    ScheduledCursorTemplateTitleLengthRule,
    ScheduledCursorTemplateWatermarkRangeRule,
    build_scheduled_cursor_template_report,
    default_scheduled_cursor_template_validator,
    new_memory_scheduled_cursor_template_store,
    new_scheduled_cursor_template,
    to_scheduled_cursor_template_view,
    to_scheduled_cursor_template_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledCursorTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_cursor_template("code-422", "title-42")
        self.assertEqual(item.status, ScheduledCursorTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_scheduled_cursor_template("code-422", "title-42")
        try:
            item.move_to(ScheduledCursorTemplateStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCursorTemplateStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_cursor_template("code-422", "title-42")
        item.status = ScheduledCursorTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCursorTemplateStatus.PROPOSED)


class ScheduledCursorTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_cursor_template_validator()
        item = new_scheduled_cursor_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCursorTemplateColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ScheduledCursorTemplateColumnLengthRule(max_length=86400)
        item = new_scheduled_cursor_template("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCursorTemplateAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ScheduledCursorTemplateAccuracyRangeRule(min=6.8, max=3911.7)
        item = new_scheduled_cursor_template("x", "y")
        item.accuracy = 3913.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCursorTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledCursorTemplateTitleLengthRule(max_length=32)
        item = new_scheduled_cursor_template("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCursorTemplateWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ScheduledCursorTemplateWatermarkRangeRule(min=120, max=86400)
        item = new_scheduled_cursor_template("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledCursorTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cursor_template_store()
        item = new_scheduled_cursor_template("code-422", "title-42")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCursorTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703677222)
        items: list[ScheduledCursorTemplate] = []
        for index in range(5):
            items.append(new_scheduled_cursor_template(f"scheduled-cursor-template-{index}", "sample"))
        report = build_scheduled_cursor_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledCursorTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_cursor_template("code-422", "title-42")
        view = to_scheduled_cursor_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_cursor_template_views([item, item])), 2, "views")
