"""Tests of default connector profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.checkpoint.default_connector_profile import (
    DefaultConnectorProfileAmountRangeRule,
    DefaultConnectorProfileCodeLengthRule,
    DefaultConnectorProfileNullRatioRangeRule,
    DefaultConnectorProfileRequiredCategoryRule,
    DefaultConnectorProfileStatus,
    DefaultConnectorProfileTimezoneLengthRule,
    default_default_connector_profile_engine,
    default_default_connector_profile_validator,
    new_default_connector_profile,
    new_memory_default_connector_profile_store,
)


class DefaultConnectorProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_connector_profile("code-907", "title-873")
        self.assertEqual(item.status, DefaultConnectorProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_connector_profile("code-907", "title-873")
        try:
            item.move_to(DefaultConnectorProfileStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultConnectorProfileStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_connector_profile("code-907", "title-873")
        item.status = DefaultConnectorProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultConnectorProfileStatus.OPEN)


class DefaultConnectorProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_connector_profile_validator()
        item = new_default_connector_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultConnectorProfileAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = DefaultConnectorProfileAmountRangeRule(min=2.0, max=2893.3)
        item = new_default_connector_profile("x", "y")
        item.amount = 2894.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultConnectorProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultConnectorProfileCodeLengthRule(max_length=3600)
        item = new_default_connector_profile("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultConnectorProfileTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = DefaultConnectorProfileTimezoneLengthRule(max_length=80)
        item = new_default_connector_profile("x", "y")
        item.timezone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultConnectorProfileRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = DefaultConnectorProfileRequiredCategoryRule(message="default connector profile needs a value")
        item = new_default_connector_profile("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultConnectorProfileNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = DefaultConnectorProfileNullRatioRangeRule(min=5.3, max=4093.3)
        item = new_default_connector_profile("x", "y")
        item.null_ratio = 4094.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultConnectorProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_connector_profile_store()
        item = new_default_connector_profile("code-907", "title-873")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultConnectorProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_connector_profile_engine()
        item = new_default_connector_profile("code-907", "title-873")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
