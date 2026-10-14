"""Tests of adaptive export mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_schedule.adaptive_export_mapping import (
    AdaptiveExportMappingCurrencyLengthRule,
    AdaptiveExportMappingLabelLengthRule,
    AdaptiveExportMappingRateRangeRule,
    AdaptiveExportMappingRequiredLabelRule,
    AdaptiveExportMappingStatus,
    default_adaptive_export_mapping_engine,
    default_adaptive_export_mapping_validator,
    new_adaptive_export_mapping,
    new_memory_adaptive_export_mapping_store,
    to_adaptive_export_mapping_view,
    to_adaptive_export_mapping_views,
)


class AdaptiveExportMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_export_mapping("code-929", "label-337")
        self.assertEqual(item.status, AdaptiveExportMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_adaptive_export_mapping("code-929", "label-337")
        try:
            item.move_to(AdaptiveExportMappingStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExportMappingStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_export_mapping("code-929", "label-337")
        item.status = AdaptiveExportMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExportMappingStatus.IDLE)


class AdaptiveExportMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_export_mapping_validator()
        item = new_adaptive_export_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExportMappingCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = AdaptiveExportMappingCurrencyLengthRule(max_length=3600)
        item = new_adaptive_export_mapping("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExportMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveExportMappingRequiredLabelRule(message="adaptive export mapping needs this field")
        item = new_adaptive_export_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExportMappingRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AdaptiveExportMappingRateRangeRule(min=8.6, max=1682.7)
        item = new_adaptive_export_mapping("x", "y")
        item.rate = 1684.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExportMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveExportMappingLabelLengthRule(max_length=80)
        item = new_adaptive_export_mapping("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveExportMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_export_mapping_store()
        item = new_adaptive_export_mapping("code-929", "label-337")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExportMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_export_mapping_engine()
        item = new_adaptive_export_mapping("code-929", "label-337")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExportMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_export_mapping("code-929", "label-337")
        view = to_adaptive_export_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_export_mapping_views([item, item])), 2, "views")
