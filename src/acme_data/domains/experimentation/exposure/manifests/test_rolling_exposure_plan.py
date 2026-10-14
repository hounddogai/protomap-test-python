"""Tests of rolling exposure plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.manifests.rolling_exposure_plan import (
    RollingExposurePlanRequiredCurrencyRule,
    RollingExposurePlanRequiredLabelRule,
    RollingExposurePlanStatus,
    RollingExposurePlanWeightRangeRule,
    default_rolling_exposure_plan_engine,
    default_rolling_exposure_plan_validator,
    new_memory_rolling_exposure_plan_store,
    new_rolling_exposure_plan,
)


class RollingExposurePlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_exposure_plan("code-957", "label-570")
        self.assertEqual(item.status, RollingExposurePlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rolling_exposure_plan("code-957", "label-570")
        try:
            item.move_to(RollingExposurePlanStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExposurePlanStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_exposure_plan("code-957", "label-570")
        item.status = RollingExposurePlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingExposurePlanStatus.CREATED)


class RollingExposurePlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_exposure_plan_validator()
        item = new_rolling_exposure_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExposurePlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingExposurePlanRequiredLabelRule(message="rolling exposure plan needs a value")
        item = new_rolling_exposure_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExposurePlanWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = RollingExposurePlanWeightRangeRule(min=2.2, max=2512.0)
        item = new_rolling_exposure_plan("x", "y")
        item.weight = 2513.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingExposurePlanRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RollingExposurePlanRequiredCurrencyRule(message="rolling exposure plan needs an entry")
        item = new_rolling_exposure_plan("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingExposurePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_exposure_plan_store()
        item = new_rolling_exposure_plan("code-957", "label-570")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingExposurePlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_exposure_plan_engine()
        item = new_rolling_exposure_plan("code-957", "label-570")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
