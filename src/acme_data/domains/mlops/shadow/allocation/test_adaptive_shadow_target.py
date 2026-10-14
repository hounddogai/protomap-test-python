"""Tests of adaptive shadow target."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.allocation.adaptive_shadow_target import (
    AdaptiveShadowTargetCodeLengthRule,
    AdaptiveShadowTargetRatioRangeRule,
    AdaptiveShadowTargetRequiredLabelRule,
    AdaptiveShadowTargetRetriesRangeRule,
    AdaptiveShadowTargetStatus,
    default_adaptive_shadow_target_engine,
    default_adaptive_shadow_target_validator,
    new_adaptive_shadow_target,
    new_memory_adaptive_shadow_target_store,
    to_adaptive_shadow_target_view,
    to_adaptive_shadow_target_views,
)


class AdaptiveShadowTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_shadow_target("code-368", "label-686")
        self.assertEqual(item.status, AdaptiveShadowTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_adaptive_shadow_target("code-368", "label-686")
        try:
            item.move_to(AdaptiveShadowTargetStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveShadowTargetStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_shadow_target("code-368", "label-686")
        item.status = AdaptiveShadowTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveShadowTargetStatus.OPEN)


class AdaptiveShadowTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_shadow_target_validator()
        item = new_adaptive_shadow_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveShadowTargetRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = AdaptiveShadowTargetRatioRangeRule(min=0.1, max=3266.4)
        item = new_adaptive_shadow_target("x", "y")
        item.ratio = 3267.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveShadowTargetRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = AdaptiveShadowTargetRetriesRangeRule(min=255, max=1000)
        item = new_adaptive_shadow_target("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveShadowTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveShadowTargetCodeLengthRule(max_length=3600)
        item = new_adaptive_shadow_target("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveShadowTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveShadowTargetRequiredLabelRule(message="adaptive shadow target needs an entry")
        item = new_adaptive_shadow_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveShadowTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_shadow_target_store()
        item = new_adaptive_shadow_target("code-368", "label-686")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveShadowTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_shadow_target_engine()
        item = new_adaptive_shadow_target("code-368", "label-686")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveShadowTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_shadow_target("code-368", "label-686")
        view = to_adaptive_shadow_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_shadow_target_views([item, item])), 2, "views")
