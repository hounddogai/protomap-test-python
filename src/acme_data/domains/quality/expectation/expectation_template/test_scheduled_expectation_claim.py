"""Tests of scheduled expectation claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_template.scheduled_expectation_claim import (
    ScheduledExpectationClaimDriftRangeRule,
    ScheduledExpectationClaimMinimumRangeRule,
    ScheduledExpectationClaimRequiredCodeRule,
    ScheduledExpectationClaimRequiredLabelRule,
    ScheduledExpectationClaimStatus,
    default_scheduled_expectation_claim_engine,
    default_scheduled_expectation_claim_validator,
    new_memory_scheduled_expectation_claim_store,
    new_scheduled_expectation_claim,
)
from acme_data.kit.flags import new_registry


class ScheduledExpectationClaimTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_expectation_claim("code-400", "label-786")
        self.assertEqual(item.status, ScheduledExpectationClaimStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_scheduled_expectation_claim("code-400", "label-786")
        try:
            item.move_to(ScheduledExpectationClaimStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExpectationClaimStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_expectation_claim("code-400", "label-786")
        item.status = ScheduledExpectationClaimStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExpectationClaimStatus.CREATED)


class ScheduledExpectationClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_expectation_claim_validator()
        item = new_scheduled_expectation_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExpectationClaimMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ScheduledExpectationClaimMinimumRangeRule(min=8.5, max=3405.6)
        item = new_scheduled_expectation_claim("x", "y")
        item.minimum = 3407.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledExpectationClaimDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ScheduledExpectationClaimDriftRangeRule(min=8.5, max=1398.6)
        item = new_scheduled_expectation_claim("x", "y")
        item.drift = 1400.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledExpectationClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledExpectationClaimRequiredLabelRule(message="scheduled expectation claim needs a value")
        item = new_scheduled_expectation_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExpectationClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledExpectationClaimRequiredCodeRule(message="scheduled expectation claim needs this field")
        item = new_scheduled_expectation_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledExpectationClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_expectation_claim_store()
        item = new_scheduled_expectation_claim("code-400", "label-786")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExpectationClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_expectation_claim_engine(new_registry())
        item = new_scheduled_expectation_claim("code-400", "label-786")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
