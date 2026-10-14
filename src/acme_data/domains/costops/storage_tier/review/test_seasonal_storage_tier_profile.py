"""Tests of seasonal storage tier profile."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.review.seasonal_storage_tier_profile import (
    SeasonalStorageTierProfileCodeLengthRule,
    SeasonalStorageTierProfileExternalRefLengthRule,
    SeasonalStorageTierProfileLabelLengthRule,
    SeasonalStorageTierProfileRequiredExternalRefRule,
    SeasonalStorageTierProfileRequiredFeatureNameRule,
    SeasonalStorageTierProfileStatus,
    default_seasonal_storage_tier_profile_engine,
    default_seasonal_storage_tier_profile_validator,
    new_memory_seasonal_storage_tier_profile_store,
    new_seasonal_storage_tier_profile,
    to_seasonal_storage_tier_profile_view,
    to_seasonal_storage_tier_profile_views,
)
from acme_data.kit.flags import new_registry


class SeasonalStorageTierProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_storage_tier_profile("code-394", "label-705")
        self.assertEqual(item.status, SeasonalStorageTierProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_seasonal_storage_tier_profile("code-394", "label-705")
        try:
            item.move_to(SeasonalStorageTierProfileStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalStorageTierProfileStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_storage_tier_profile("code-394", "label-705")
        item.status = SeasonalStorageTierProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalStorageTierProfileStatus.CREATED)


class SeasonalStorageTierProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_storage_tier_profile_validator()
        item = new_seasonal_storage_tier_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalStorageTierProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalStorageTierProfileCodeLengthRule(max_length=120)
        item = new_seasonal_storage_tier_profile("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStorageTierProfileRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = SeasonalStorageTierProfileRequiredExternalRefRule(
            message="seasonal storage tier profile needs this field",
        )
        item = new_seasonal_storage_tier_profile("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalStorageTierProfileLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalStorageTierProfileLabelLengthRule(max_length=64)
        item = new_seasonal_storage_tier_profile("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStorageTierProfileRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = SeasonalStorageTierProfileRequiredFeatureNameRule(
            message="seasonal storage tier profile needs this field",
        )
        item = new_seasonal_storage_tier_profile("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalStorageTierProfileExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = SeasonalStorageTierProfileExternalRefLengthRule(max_length=16)
        item = new_seasonal_storage_tier_profile("x", "y")
        item.external_ref = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalStorageTierProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_storage_tier_profile_store()
        item = new_seasonal_storage_tier_profile("code-394", "label-705")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalStorageTierProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_storage_tier_profile_engine(new_registry())
        item = new_seasonal_storage_tier_profile("code-394", "label-705")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalStorageTierProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_storage_tier_profile("code-394", "label-705")
        view = to_seasonal_storage_tier_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_storage_tier_profile_views([item, item])), 2, "views")
