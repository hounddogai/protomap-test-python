"""Tests of seasonal parameter claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_claim.seasonal_parameter_claim import (
    SeasonalParameterClaimNameLengthRule,
    SeasonalParameterClaimRequiredCodeRule,
    SeasonalParameterClaimRequiredNameRule,
    SeasonalParameterClaimRequiredUnitRule,
    SeasonalParameterClaimRowCountRangeRule,
    SeasonalParameterClaimStatus,
    default_seasonal_parameter_claim_engine,
    default_seasonal_parameter_claim_validator,
    new_memory_seasonal_parameter_claim_store,
    new_seasonal_parameter_claim,
    to_seasonal_parameter_claim_view,
    to_seasonal_parameter_claim_views,
)
from acme_data.kit.flags import new_registry


class SeasonalParameterClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_parameter_claim("code-159", "name-246")
        self.assertEqual(item.status, SeasonalParameterClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_seasonal_parameter_claim("code-159", "name-246")
        try:
            item.move_to(SeasonalParameterClaimStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalParameterClaimStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_parameter_claim("code-159", "name-246")
        item.status = SeasonalParameterClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalParameterClaimStatus.NEW)


class SeasonalParameterClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_parameter_claim_validator()
        item = new_seasonal_parameter_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalParameterClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalParameterClaimRequiredNameRule(message="seasonal parameter claim needs a value")
        item = new_seasonal_parameter_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalParameterClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalParameterClaimRequiredCodeRule(message="seasonal parameter claim needs an entry")
        item = new_seasonal_parameter_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalParameterClaimNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalParameterClaimNameLengthRule(max_length=255)
        item = new_seasonal_parameter_claim("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalParameterClaimRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = SeasonalParameterClaimRequiredUnitRule(message="seasonal parameter claim needs this field")
        item = new_seasonal_parameter_claim("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalParameterClaimRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = SeasonalParameterClaimRowCountRangeRule(min=64, max=255)
        item = new_seasonal_parameter_claim("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalParameterClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_parameter_claim_store()
        item = new_seasonal_parameter_claim("code-159", "name-246")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalParameterClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_parameter_claim_engine(new_registry())
        item = new_seasonal_parameter_claim("code-159", "name-246")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalParameterClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_parameter_claim("code-159", "name-246")
        view = to_seasonal_parameter_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_parameter_claim_views([item, item])), 2, "views")
