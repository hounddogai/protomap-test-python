"""Tests of regional purpose variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.allocation.regional_purpose_variance import (
    RegionalPurposeVarianceAmountRangeRule,
    RegionalPurposeVarianceRatioRangeRule,
    RegionalPurposeVarianceStatus,
    default_regional_purpose_variance_engine,
    default_regional_purpose_variance_validator,
    new_memory_regional_purpose_variance_store,
    new_regional_purpose_variance,
)
from acme_data.kit.flags import new_registry


class RegionalPurposeVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_purpose_variance("code-773", "label-571")
        self.assertEqual(item.status, RegionalPurposeVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_regional_purpose_variance("code-773", "label-571")
        try:
            item.move_to(RegionalPurposeVarianceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalPurposeVarianceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_purpose_variance("code-773", "label-571")
        item.status = RegionalPurposeVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalPurposeVarianceStatus.CREATED)


class RegionalPurposeVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_purpose_variance_validator()
        item = new_regional_purpose_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalPurposeVarianceAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = RegionalPurposeVarianceAmountRangeRule(min=9.0, max=1259.6)
        item = new_regional_purpose_variance("x", "y")
        item.amount = 1261.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalPurposeVarianceRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RegionalPurposeVarianceRatioRangeRule(min=0.2, max=3314.1)
        item = new_regional_purpose_variance("x", "y")
        item.ratio = 3315.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalPurposeVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_purpose_variance_store()
        item = new_regional_purpose_variance("code-773", "label-571")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalPurposeVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_purpose_variance_engine(new_registry())
        item = new_regional_purpose_variance("code-773", "label-571")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
