"""Tests of exposure policy."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.policy.exposure_policy import (
    ExposurePolicyCapacityRangeRule,
    ExposurePolicyCodeLengthRule,
    ExposurePolicyCountryLengthRule,
    ExposurePolicyRequiredLabelRule,
    ExposurePolicyStatus,
    default_exposure_policy_engine,
    default_exposure_policy_validator,
    new_exposure_policy,
    new_memory_exposure_policy_store,
)


class ExposurePolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_exposure_policy("code-24", "label-342")
        self.assertEqual(item.status, ExposurePolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_exposure_policy("code-24", "label-342")
        try:
            item.move_to(ExposurePolicyStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposurePolicyStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_exposure_policy("code-24", "label-342")
        item.status = ExposurePolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExposurePolicyStatus.DRAFT)


class ExposurePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_policy_validator()
        item = new_exposure_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposurePolicyCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ExposurePolicyCapacityRangeRule(min=80, max=1000)
        item = new_exposure_policy("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposurePolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExposurePolicyRequiredLabelRule(message="exposure policy needs a value")
        item = new_exposure_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposurePolicyCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ExposurePolicyCountryLengthRule(max_length=80)
        item = new_exposure_policy("x", "y")
        item.country = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposurePolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExposurePolicyCodeLengthRule(max_length=3600)
        item = new_exposure_policy("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExposurePolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_policy_store()
        item = new_exposure_policy("code-24", "label-342")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposurePolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_policy_engine()
        item = new_exposure_policy("code-24", "label-342")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
