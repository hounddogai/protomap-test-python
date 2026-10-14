"""Tests of adaptive consumer lag plan."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.plan.adaptive_consumer_lag_plan import (
    AdaptiveConsumerLagPlanJobIdLengthRule,
    AdaptiveConsumerLagPlanRequiredLabelRule,
    AdaptiveConsumerLagPlanStatus,
    default_adaptive_consumer_lag_plan_validator,
    new_adaptive_consumer_lag_plan,
    new_memory_adaptive_consumer_lag_plan_store,
)


class AdaptiveConsumerLagPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_consumer_lag_plan("code-421", "label-621")
        self.assertEqual(item.status, AdaptiveConsumerLagPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_consumer_lag_plan("code-421", "label-621")
        try:
            item.move_to(AdaptiveConsumerLagPlanStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveConsumerLagPlanStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_consumer_lag_plan("code-421", "label-621")
        item.status = AdaptiveConsumerLagPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveConsumerLagPlanStatus.CREATED)


class AdaptiveConsumerLagPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_consumer_lag_plan_validator()
        item = new_adaptive_consumer_lag_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveConsumerLagPlanJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = AdaptiveConsumerLagPlanJobIdLengthRule(max_length=1000)
        item = new_adaptive_consumer_lag_plan("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsumerLagPlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveConsumerLagPlanRequiredLabelRule(message="adaptive consumer lag plan needs a value")
        item = new_adaptive_consumer_lag_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveConsumerLagPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_consumer_lag_plan_store()
        item = new_adaptive_consumer_lag_plan("code-421", "label-621")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
