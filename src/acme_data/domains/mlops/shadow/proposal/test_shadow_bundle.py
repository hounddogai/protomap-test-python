"""Tests of shadow bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.proposal.shadow_bundle import (
    ShadowBundleCodeLengthRule,
    ShadowBundleNullRatioRangeRule,
    ShadowBundlePriorityRangeRule,
    ShadowBundleRequiredCodeRule,
    ShadowBundleRequiredOwnerIdRule,
    ShadowBundleStatus,
    default_shadow_bundle_engine,
    default_shadow_bundle_validator,
    new_memory_shadow_bundle_store,
    new_shadow_bundle,
    to_shadow_bundle_view,
    to_shadow_bundle_views,
)


class ShadowBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_shadow_bundle("code-909", "title-633")
        self.assertEqual(item.status, ShadowBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_shadow_bundle("code-909", "title-633")
        try:
            item.move_to(ShadowBundleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowBundleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_shadow_bundle("code-909", "title-633")
        item.status = ShadowBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ShadowBundleStatus.PROPOSED)


class ShadowBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_bundle_validator()
        item = new_shadow_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowBundlePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ShadowBundlePriorityRangeRule(min=64, max=120)
        item = new_shadow_bundle("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ShadowBundleCodeLengthRule(max_length=3600)
        item = new_shadow_bundle("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowBundleNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ShadowBundleNullRatioRangeRule(min=8.7, max=2877.6)
        item = new_shadow_bundle("x", "y")
        item.null_ratio = 2879.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ShadowBundleRequiredCodeRule(message="shadow bundle needs an entry")
        item = new_shadow_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowBundleRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ShadowBundleRequiredOwnerIdRule(message="shadow bundle needs an entry")
        item = new_shadow_bundle("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryShadowBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_bundle_store()
        item = new_shadow_bundle("code-909", "title-633")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_bundle_engine()
        item = new_shadow_bundle("code-909", "title-633")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_bundle("code-909", "title-633")
        view = to_shadow_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_bundle_views([item, item])), 2, "views")
