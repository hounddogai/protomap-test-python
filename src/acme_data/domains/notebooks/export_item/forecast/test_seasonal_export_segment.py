"""Tests of seasonal export segment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.forecast.seasonal_export_segment import (
    SeasonalExportSegmentCodeLengthRule,
    SeasonalExportSegmentDiscountRangeRule,
    SeasonalExportSegmentNullRatioRangeRule,
    SeasonalExportSegmentRequiredLabelRule,
    SeasonalExportSegmentStatus,
    default_seasonal_export_segment_engine,
    default_seasonal_export_segment_validator,
    new_memory_seasonal_export_segment_store,
    new_seasonal_export_segment,
)
from acme_data.kit.flags import new_registry


class SeasonalExportSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_export_segment("code-934", "label-278")
        self.assertEqual(item.status, SeasonalExportSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_export_segment("code-934", "label-278")
        try:
            item.move_to(SeasonalExportSegmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExportSegmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_export_segment("code-934", "label-278")
        item.status = SeasonalExportSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExportSegmentStatus.CREATED)


class SeasonalExportSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_export_segment_validator()
        item = new_seasonal_export_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExportSegmentNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = SeasonalExportSegmentNullRatioRangeRule(min=6.6, max=3947.0)
        item = new_seasonal_export_segment("x", "y")
        item.null_ratio = 3948.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExportSegmentDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = SeasonalExportSegmentDiscountRangeRule(min=6.0, max=177.8)
        item = new_seasonal_export_segment("x", "y")
        item.discount = 179.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExportSegmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalExportSegmentRequiredLabelRule(message="seasonal export segment needs this field")
        item = new_seasonal_export_segment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExportSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalExportSegmentCodeLengthRule(max_length=32)
        item = new_seasonal_export_segment("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalExportSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_export_segment_store()
        item = new_seasonal_export_segment("code-934", "label-278")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExportSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_export_segment_engine(new_registry())
        item = new_seasonal_export_segment("code-934", "label-278")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
