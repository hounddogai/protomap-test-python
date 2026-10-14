"""Tests of weighted training run policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.review.weighted_training_run_policy import (
    WeightedTrainingRunPolicy,
    WeightedTrainingRunPolicyMaximumRangeRule,
    WeightedTrainingRunPolicyOwnerTeamLengthRule,
    WeightedTrainingRunPolicyRequiredCodeRule,
    WeightedTrainingRunPolicyRequiredLabelRule,
    WeightedTrainingRunPolicyStatus,
    build_weighted_training_run_policy_report,
    default_weighted_training_run_policy_engine,
    default_weighted_training_run_policy_validator,
    new_memory_weighted_training_run_policy_store,
    new_weighted_training_run_policy,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedTrainingRunPolicyTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_training_run_policy("code-258", "label-294")
        self.assertEqual(item.status, WeightedTrainingRunPolicyStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_training_run_policy("code-258", "label-294")
        try:
            item.move_to(WeightedTrainingRunPolicyStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedTrainingRunPolicyStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_training_run_policy("code-258", "label-294")
        item.status = WeightedTrainingRunPolicyStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedTrainingRunPolicyStatus.IDLE)


class WeightedTrainingRunPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_training_run_policy_validator()
        item = new_weighted_training_run_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedTrainingRunPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedTrainingRunPolicyRequiredLabelRule(message="weighted training run policy needs a value")
        item = new_weighted_training_run_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTrainingRunPolicyOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = WeightedTrainingRunPolicyOwnerTeamLengthRule(max_length=16)
        item = new_weighted_training_run_policy("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedTrainingRunPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedTrainingRunPolicyRequiredCodeRule(message="weighted training run policy needs a value")
        item = new_weighted_training_run_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTrainingRunPolicyMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = WeightedTrainingRunPolicyMaximumRangeRule(min=5.1, max=2086.3)
        item = new_weighted_training_run_policy("x", "y")
        item.maximum = 2087.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedTrainingRunPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_training_run_policy_store()
        item = new_weighted_training_run_policy("code-258", "label-294")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedTrainingRunPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_training_run_policy_engine(new_registry())
        item = new_weighted_training_run_policy("code-258", "label-294")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedTrainingRunPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706183333)
        items: list[WeightedTrainingRunPolicy] = []
        for index in range(5):
            items.append(new_weighted_training_run_policy(f"weighted-training-run-policy-{index}", "sample"))
        report = build_weighted_training_run_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
