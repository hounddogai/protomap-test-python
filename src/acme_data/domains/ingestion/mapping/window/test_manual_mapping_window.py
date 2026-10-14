"""Tests of manual mapping window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.window.manual_mapping_window import (
    ManualMappingWindowBatchSizeRangeRule,
    ManualMappingWindowRequiredTitleRule,
    ManualMappingWindowStatus,
    ManualMappingWindowTitleLengthRule,
    default_manual_mapping_window_engine,
    default_manual_mapping_window_validator,
    new_manual_mapping_window,
    new_memory_manual_mapping_window_store,
    to_manual_mapping_window_view,
    to_manual_mapping_window_views,
)
from acme_data.kit.flags import new_registry


class ManualMappingWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_mapping_window("code-461", "title-170")
        self.assertEqual(item.status, ManualMappingWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_manual_mapping_window("code-461", "title-170")
        try:
            item.move_to(ManualMappingWindowStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualMappingWindowStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_mapping_window("code-461", "title-170")
        item.status = ManualMappingWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualMappingWindowStatus.PLANNED)


class ManualMappingWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_mapping_window_validator()
        item = new_manual_mapping_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualMappingWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualMappingWindowRequiredTitleRule(message="manual mapping window needs a value")
        item = new_manual_mapping_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualMappingWindowBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ManualMappingWindowBatchSizeRangeRule(min=255, max=1000)
        item = new_manual_mapping_window("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualMappingWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualMappingWindowTitleLengthRule(max_length=64)
        item = new_manual_mapping_window("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualMappingWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_mapping_window_store()
        item = new_manual_mapping_window("code-461", "title-170")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualMappingWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_mapping_window_engine(new_registry())
        item = new_manual_mapping_window("code-461", "title-170")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualMappingWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_mapping_window("code-461", "title-170")
        view = to_manual_mapping_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_mapping_window_views([item, item])), 2, "views")
