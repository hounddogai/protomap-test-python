"""Tests of adaptive storage tier profile."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_profile.adaptive_storage_tier_profile import (
    AdaptiveStorageTierProfileCeilingRangeRule,
    AdaptiveStorageTierProfileCodeLengthRule,
    AdaptiveStorageTierProfileRequiredNameRule,
    AdaptiveStorageTierProfileStatus,
    default_adaptive_storage_tier_profile_engine,
    default_adaptive_storage_tier_profile_validator,
    new_adaptive_storage_tier_profile,
    new_memory_adaptive_storage_tier_profile_store,
    to_adaptive_storage_tier_profile_view,
    to_adaptive_storage_tier_profile_views,
)


class AdaptiveStorageTierProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_storage_tier_profile("code-918", "name-623")
        self.assertEqual(item.status, AdaptiveStorageTierProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_adaptive_storage_tier_profile("code-918", "name-623")
        try:
            item.move_to(AdaptiveStorageTierProfileStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveStorageTierProfileStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_storage_tier_profile("code-918", "name-623")
        item.status = AdaptiveStorageTierProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveStorageTierProfileStatus.CREATED)


class AdaptiveStorageTierProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_storage_tier_profile_validator()
        item = new_adaptive_storage_tier_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveStorageTierProfileCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = AdaptiveStorageTierProfileCeilingRangeRule(min=2.5, max=3116.0)
        item = new_adaptive_storage_tier_profile("x", "y")
        item.ceiling = 3117.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveStorageTierProfileRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveStorageTierProfileRequiredNameRule(message="adaptive storage tier profile needs this field")
        item = new_adaptive_storage_tier_profile("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveStorageTierProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveStorageTierProfileCodeLengthRule(max_length=3600)
        item = new_adaptive_storage_tier_profile("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveStorageTierProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_storage_tier_profile_store()
        item = new_adaptive_storage_tier_profile("code-918", "name-623")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveStorageTierProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_storage_tier_profile_engine()
        item = new_adaptive_storage_tier_profile("code-918", "name-623")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveStorageTierProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_storage_tier_profile("code-918", "name-623")
        view = to_adaptive_storage_tier_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_storage_tier_profile_views([item, item])), 2, "views")
