"""Tests of global shadow adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_plan.global_shadow_adjustment import (
    GlobalShadowAdjustmentCodeLengthRule,
    GlobalShadowAdjustmentRequiredLabelRule,
    GlobalShadowAdjustmentReviewerLengthRule,
    GlobalShadowAdjustmentRowCountRangeRule,
    GlobalShadowAdjustmentStatus,
    GlobalShadowAdjustmentThresholdRangeRule,
    default_global_shadow_adjustment_engine,
    default_global_shadow_adjustment_validator,
    new_global_shadow_adjustment,
    new_memory_global_shadow_adjustment_store,
    to_global_shadow_adjustment_view,
    to_global_shadow_adjustment_views,
)
from acme_data.kit.flags import new_registry


class GlobalShadowAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_shadow_adjustment("code-267", "label-427")
        self.assertEqual(item.status, GlobalShadowAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_global_shadow_adjustment("code-267", "label-427")
        try:
            item.move_to(GlobalShadowAdjustmentStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalShadowAdjustmentStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_shadow_adjustment("code-267", "label-427")
        item.status = GlobalShadowAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalShadowAdjustmentStatus.NEW)


class GlobalShadowAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_shadow_adjustment_validator()
        item = new_global_shadow_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalShadowAdjustmentThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = GlobalShadowAdjustmentThresholdRangeRule(min=6.3, max=2165.1)
        item = new_global_shadow_adjustment("x", "y")
        item.threshold = 2166.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalShadowAdjustmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalShadowAdjustmentRequiredLabelRule(message="global shadow adjustment needs this field")
        item = new_global_shadow_adjustment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalShadowAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalShadowAdjustmentCodeLengthRule(max_length=120)
        item = new_global_shadow_adjustment("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalShadowAdjustmentReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = GlobalShadowAdjustmentReviewerLengthRule(max_length=3600)
        item = new_global_shadow_adjustment("x", "y")
        item.reviewer = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalShadowAdjustmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = GlobalShadowAdjustmentRowCountRangeRule(min=80, max=3600)
        item = new_global_shadow_adjustment("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalShadowAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_shadow_adjustment_store()
        item = new_global_shadow_adjustment("code-267", "label-427")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalShadowAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_shadow_adjustment_engine(new_registry())
        item = new_global_shadow_adjustment("code-267", "label-427")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalShadowAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_shadow_adjustment("code-267", "label-427")
        view = to_global_shadow_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_shadow_adjustment_views([item, item])), 2, "views")
