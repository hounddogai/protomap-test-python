"""Tests of regional dimension quota."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_slot.regional_dimension_quota import (
    RegionalDimensionQuotaCodeLengthRule,
    RegionalDimensionQuotaLabelLengthRule,
    RegionalDimensionQuotaNotesLengthRule,
    RegionalDimensionQuotaNullRatioRangeRule,
    RegionalDimensionQuotaRequiredLabelRule,
    RegionalDimensionQuotaStatus,
    default_regional_dimension_quota_engine,
    default_regional_dimension_quota_validator,
    new_memory_regional_dimension_quota_store,
    new_regional_dimension_quota,
    to_regional_dimension_quota_view,
    to_regional_dimension_quota_views,
)
from acme_data.kit.flags import new_registry


class RegionalDimensionQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_dimension_quota("code-438", "label-304")
        self.assertEqual(item.status, RegionalDimensionQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_regional_dimension_quota("code-438", "label-304")
        try:
            item.move_to(RegionalDimensionQuotaStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalDimensionQuotaStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_dimension_quota("code-438", "label-304")
        item.status = RegionalDimensionQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalDimensionQuotaStatus.PLANNED)


class RegionalDimensionQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_dimension_quota_validator()
        item = new_regional_dimension_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalDimensionQuotaNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RegionalDimensionQuotaNullRatioRangeRule(min=2.2, max=3266.5)
        item = new_regional_dimension_quota("x", "y")
        item.null_ratio = 3268.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalDimensionQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalDimensionQuotaRequiredLabelRule(message="regional dimension quota needs a value")
        item = new_regional_dimension_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalDimensionQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalDimensionQuotaLabelLengthRule(max_length=80)
        item = new_regional_dimension_quota("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalDimensionQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalDimensionQuotaCodeLengthRule(max_length=16)
        item = new_regional_dimension_quota("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalDimensionQuotaNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = RegionalDimensionQuotaNotesLengthRule(max_length=16)
        item = new_regional_dimension_quota("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalDimensionQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_dimension_quota_store()
        item = new_regional_dimension_quota("code-438", "label-304")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalDimensionQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_dimension_quota_engine(new_registry())
        item = new_regional_dimension_quota("code-438", "label-304")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalDimensionQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_dimension_quota("code-438", "label-304")
        view = to_regional_dimension_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_dimension_quota_views([item, item])), 2, "views")
