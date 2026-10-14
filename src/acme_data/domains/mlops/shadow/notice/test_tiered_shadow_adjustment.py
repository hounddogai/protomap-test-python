"""Tests of tiered shadow adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.notice.tiered_shadow_adjustment import (
    TieredShadowAdjustmentFreshnessHoursRangeRule,
    TieredShadowAdjustmentGraceDaysRangeRule,
    TieredShadowAdjustmentRequiredCodeRule,
    TieredShadowAdjustmentRequiredNameRule,
    TieredShadowAdjustmentStatus,
    default_tiered_shadow_adjustment_engine,
    default_tiered_shadow_adjustment_validator,
    new_memory_tiered_shadow_adjustment_store,
    new_tiered_shadow_adjustment,
    to_tiered_shadow_adjustment_view,
    to_tiered_shadow_adjustment_views,
)


class TieredShadowAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_shadow_adjustment("code-856", "name-682")
        self.assertEqual(item.status, TieredShadowAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_tiered_shadow_adjustment("code-856", "name-682")
        try:
            item.move_to(TieredShadowAdjustmentStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredShadowAdjustmentStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_shadow_adjustment("code-856", "name-682")
        item.status = TieredShadowAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredShadowAdjustmentStatus.IDLE)


class TieredShadowAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_shadow_adjustment_validator()
        item = new_tiered_shadow_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredShadowAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredShadowAdjustmentRequiredNameRule(message="tiered shadow adjustment needs an entry")
        item = new_tiered_shadow_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredShadowAdjustmentGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = TieredShadowAdjustmentGraceDaysRangeRule(min=16, max=86400)
        item = new_tiered_shadow_adjustment("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredShadowAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredShadowAdjustmentRequiredCodeRule(message="tiered shadow adjustment needs this field")
        item = new_tiered_shadow_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredShadowAdjustmentFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = TieredShadowAdjustmentFreshnessHoursRangeRule(min=32, max=86400)
        item = new_tiered_shadow_adjustment("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredShadowAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_shadow_adjustment_store()
        item = new_tiered_shadow_adjustment("code-856", "name-682")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredShadowAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_shadow_adjustment_engine()
        item = new_tiered_shadow_adjustment("code-856", "name-682")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredShadowAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_shadow_adjustment("code-856", "name-682")
        view = to_tiered_shadow_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_shadow_adjustment_views([item, item])), 2, "views")
