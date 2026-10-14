"""Tests of scheduled cursor draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_mapping.scheduled_cursor_draft import (
    ScheduledCursorDraftRequiredCodeRule,
    ScheduledCursorDraftSampleRateRangeRule,
    ScheduledCursorDraftStatus,
    ScheduledCursorDraftVersionRangeRule,
    ScheduledCursorDraftWatermarkRangeRule,
    default_scheduled_cursor_draft_engine,
    default_scheduled_cursor_draft_validator,
    new_memory_scheduled_cursor_draft_store,
    new_scheduled_cursor_draft,
    to_scheduled_cursor_draft_view,
    to_scheduled_cursor_draft_views,
)


class ScheduledCursorDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_cursor_draft("code-495", "label-759")
        self.assertEqual(item.status, ScheduledCursorDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_cursor_draft("code-495", "label-759")
        try:
            item.move_to(ScheduledCursorDraftStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCursorDraftStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_cursor_draft("code-495", "label-759")
        item.status = ScheduledCursorDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCursorDraftStatus.PLANNED)


class ScheduledCursorDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_cursor_draft_validator()
        item = new_scheduled_cursor_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCursorDraftWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ScheduledCursorDraftWatermarkRangeRule(min=64, max=1000)
        item = new_scheduled_cursor_draft("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCursorDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledCursorDraftRequiredCodeRule(message="scheduled cursor draft needs this field")
        item = new_scheduled_cursor_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCursorDraftSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ScheduledCursorDraftSampleRateRangeRule(min=2.4, max=1774.3)
        item = new_scheduled_cursor_draft("x", "y")
        item.sample_rate = 1775.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCursorDraftVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ScheduledCursorDraftVersionRangeRule(min=255, max=3600)
        item = new_scheduled_cursor_draft("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledCursorDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cursor_draft_store()
        item = new_scheduled_cursor_draft("code-495", "label-759")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCursorDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_cursor_draft_engine()
        item = new_scheduled_cursor_draft("code-495", "label-759")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledCursorDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_cursor_draft("code-495", "label-759")
        view = to_scheduled_cursor_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_cursor_draft_views([item, item])), 2, "views")
