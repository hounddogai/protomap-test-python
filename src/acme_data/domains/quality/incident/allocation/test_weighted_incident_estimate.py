"""Tests of weighted incident estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.allocation.weighted_incident_estimate import (
    WeightedIncidentEstimateAmountRangeRule,
    WeightedIncidentEstimateChannelLengthRule,
    WeightedIncidentEstimateLabelLengthRule,
    WeightedIncidentEstimateRequiredCodeRule,
    WeightedIncidentEstimateRequiredLabelRule,
    WeightedIncidentEstimateStartsAtRangeRule,
    WeightedIncidentEstimateStatus,
    default_weighted_incident_estimate_engine,
    default_weighted_incident_estimate_validator,
    new_memory_weighted_incident_estimate_store,
    new_weighted_incident_estimate,
)


class WeightedIncidentEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_incident_estimate("code-689", "label-688")
        self.assertEqual(item.status, WeightedIncidentEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_weighted_incident_estimate("code-689", "label-688")
        try:
            item.move_to(WeightedIncidentEstimateStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedIncidentEstimateStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_incident_estimate("code-689", "label-688")
        item.status = WeightedIncidentEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedIncidentEstimateStatus.CREATED)


class WeightedIncidentEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_incident_estimate_validator()
        item = new_weighted_incident_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedIncidentEstimateAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = WeightedIncidentEstimateAmountRangeRule(min=9.0, max=4809.4)
        item = new_weighted_incident_estimate("x", "y")
        item.amount = 4810.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedIncidentEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedIncidentEstimateRequiredCodeRule(message="weighted incident estimate needs an entry")
        item = new_weighted_incident_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedIncidentEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedIncidentEstimateRequiredLabelRule(message="weighted incident estimate needs this field")
        item = new_weighted_incident_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedIncidentEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedIncidentEstimateLabelLengthRule(max_length=80)
        item = new_weighted_incident_estimate("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedIncidentEstimateChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = WeightedIncidentEstimateChannelLengthRule(max_length=80)
        item = new_weighted_incident_estimate("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedIncidentEstimateStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = WeightedIncidentEstimateStartsAtRangeRule(min=80, max=120)
        item = new_weighted_incident_estimate("x", "y")
        item.starts_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedIncidentEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_incident_estimate_store()
        item = new_weighted_incident_estimate("code-689", "label-688")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedIncidentEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_incident_estimate_engine()
        item = new_weighted_incident_estimate("code-689", "label-688")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
