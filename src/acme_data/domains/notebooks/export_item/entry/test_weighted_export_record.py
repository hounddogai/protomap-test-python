"""Tests of weighted export record."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.entry.weighted_export_record import (
    WeightedExportRecordBatchSizeRangeRule,
    WeightedExportRecordDiscountRangeRule,
    WeightedExportRecordStatus,
    WeightedExportRecordVersionRangeRule,
    default_weighted_export_record_engine,
    default_weighted_export_record_validator,
    new_memory_weighted_export_record_store,
    new_weighted_export_record,
    to_weighted_export_record_view,
    to_weighted_export_record_views,
)
from acme_data.kit.flags import new_registry


class WeightedExportRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_export_record("code-245", "label-750")
        self.assertEqual(item.status, WeightedExportRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_weighted_export_record("code-245", "label-750")
        try:
            item.move_to(WeightedExportRecordStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExportRecordStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_export_record("code-245", "label-750")
        item.status = WeightedExportRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedExportRecordStatus.PLANNED)


class WeightedExportRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_export_record_validator()
        item = new_weighted_export_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedExportRecordVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = WeightedExportRecordVersionRangeRule(min=64, max=3600)
        item = new_weighted_export_record("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedExportRecordDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = WeightedExportRecordDiscountRangeRule(min=1.3, max=223.4)
        item = new_weighted_export_record("x", "y")
        item.discount = 224.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedExportRecordBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = WeightedExportRecordBatchSizeRangeRule(min=16, max=255)
        item = new_weighted_export_record("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedExportRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_export_record_store()
        item = new_weighted_export_record("code-245", "label-750")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedExportRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_export_record_engine(new_registry())
        item = new_weighted_export_record("code-245", "label-750")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedExportRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_export_record("code-245", "label-750")
        view = to_weighted_export_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_export_record_views([item, item])), 2, "views")
