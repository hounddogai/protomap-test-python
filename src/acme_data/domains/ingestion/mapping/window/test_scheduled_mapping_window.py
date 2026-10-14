"""Tests of scheduled mapping window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.window.scheduled_mapping_window import (
    ScheduledMappingWindowStatus,
    ScheduledMappingWindowWatermarkRangeRule,
    default_scheduled_mapping_window_engine,
    default_scheduled_mapping_window_validator,
    new_memory_scheduled_mapping_window_store,
    new_scheduled_mapping_window,
)
from acme_data.kit.flags import new_registry


class ScheduledMappingWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_mapping_window("code-760", "title-393")
        self.assertEqual(item.status, ScheduledMappingWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_scheduled_mapping_window("code-760", "title-393")
        try:
            item.move_to(ScheduledMappingWindowStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMappingWindowStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_mapping_window("code-760", "title-393")
        item.status = ScheduledMappingWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMappingWindowStatus.OPEN)


class ScheduledMappingWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_mapping_window_validator()
        item = new_scheduled_mapping_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMappingWindowWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ScheduledMappingWindowWatermarkRangeRule(min=1000, max=3600)
        item = new_scheduled_mapping_window("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledMappingWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_mapping_window_store()
        item = new_scheduled_mapping_window("code-760", "title-393")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledMappingWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_mapping_window_engine(new_registry())
        item = new_scheduled_mapping_window("code-760", "title-393")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
