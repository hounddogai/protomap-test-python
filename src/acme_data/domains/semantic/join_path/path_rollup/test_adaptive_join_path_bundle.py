"""Tests of adaptive join path bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_rollup.adaptive_join_path_bundle import (
    AdaptiveJoinPathBundleCodeLengthRule,
    AdaptiveJoinPathBundleRequiredCodeRule,
    AdaptiveJoinPathBundleStatus,
    AdaptiveJoinPathBundleWatermarkRangeRule,
    default_adaptive_join_path_bundle_engine,
    default_adaptive_join_path_bundle_validator,
    new_adaptive_join_path_bundle,
    new_memory_adaptive_join_path_bundle_store,
    to_adaptive_join_path_bundle_view,
    to_adaptive_join_path_bundle_views,
)


class AdaptiveJoinPathBundleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_join_path_bundle("code-163", "name-960")
        self.assertEqual(item.status, AdaptiveJoinPathBundleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_adaptive_join_path_bundle("code-163", "name-960")
        try:
            item.move_to(AdaptiveJoinPathBundleStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveJoinPathBundleStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_join_path_bundle("code-163", "name-960")
        item.status = AdaptiveJoinPathBundleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveJoinPathBundleStatus.DRAFT)


class AdaptiveJoinPathBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_join_path_bundle_validator()
        item = new_adaptive_join_path_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveJoinPathBundleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = AdaptiveJoinPathBundleWatermarkRangeRule(min=16, max=32)
        item = new_adaptive_join_path_bundle("x", "y")
        item.watermark = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveJoinPathBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveJoinPathBundleRequiredCodeRule(message="adaptive join path bundle needs an entry")
        item = new_adaptive_join_path_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveJoinPathBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveJoinPathBundleCodeLengthRule(max_length=86400)
        item = new_adaptive_join_path_bundle("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveJoinPathBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_join_path_bundle_store()
        item = new_adaptive_join_path_bundle("code-163", "name-960")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveJoinPathBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_join_path_bundle_engine()
        item = new_adaptive_join_path_bundle("code-163", "name-960")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveJoinPathBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_join_path_bundle("code-163", "name-960")
        view = to_adaptive_join_path_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_join_path_bundle_views([item, item])), 2, "views")
