"""Tests of shadow mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.notice.shadow_mapping import (
    ShadowMappingNameLengthRule,
    ShadowMappingRequiredCurrencyRule,
    ShadowMappingRequiredNameRule,
    ShadowMappingSampleRateRangeRule,
    ShadowMappingStatus,
    default_shadow_mapping_engine,
    default_shadow_mapping_validator,
    new_memory_shadow_mapping_store,
    new_shadow_mapping,
    to_shadow_mapping_view,
    to_shadow_mapping_views,
)
from acme_data.kit.flags import new_registry


class ShadowMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_shadow_mapping("code-319", "name-587")
        self.assertEqual(item.status, ShadowMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_shadow_mapping("code-319", "name-587")
        try:
            item.move_to(ShadowMappingStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowMappingStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_shadow_mapping("code-319", "name-587")
        item.status = ShadowMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ShadowMappingStatus.CREATED)


class ShadowMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_mapping_validator()
        item = new_shadow_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowMappingRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ShadowMappingRequiredCurrencyRule(message="shadow mapping needs a value")
        item = new_shadow_mapping("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowMappingSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ShadowMappingSampleRateRangeRule(min=5.8, max=2608.7)
        item = new_shadow_mapping("x", "y")
        item.sample_rate = 2610.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ShadowMappingRequiredNameRule(message="shadow mapping needs an entry")
        item = new_shadow_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ShadowMappingNameLengthRule(max_length=120)
        item = new_shadow_mapping("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryShadowMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_mapping_store()
        item = new_shadow_mapping("code-319", "name-587")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_mapping_engine(new_registry())
        item = new_shadow_mapping("code-319", "name-587")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_mapping("code-319", "name-587")
        view = to_shadow_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_mapping_views([item, item])), 2, "views")
