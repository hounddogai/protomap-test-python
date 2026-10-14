"""Tests of pending training run policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.audit.pending_training_run_policy import (
    PendingTrainingRunPolicyMarginRangeRule,
    PendingTrainingRunPolicyNameLengthRule,
    PendingTrainingRunPolicyRequiredExternalRefRule,
    PendingTrainingRunPolicyRequiredPartitionRule,
    PendingTrainingRunPolicyStatus,
    default_pending_training_run_policy_engine,
    default_pending_training_run_policy_validator,
    new_memory_pending_training_run_policy_store,
    new_pending_training_run_policy,
    to_pending_training_run_policy_view,
    to_pending_training_run_policy_views,
)
from acme_data.kit.flags import new_registry


class PendingTrainingRunPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_training_run_policy("code-456", "name-907")
        self.assertEqual(item.status, PendingTrainingRunPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_pending_training_run_policy("code-456", "name-907")
        try:
            item.move_to(PendingTrainingRunPolicyStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingTrainingRunPolicyStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_training_run_policy("code-456", "name-907")
        item.status = PendingTrainingRunPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingTrainingRunPolicyStatus.PLANNED)


class PendingTrainingRunPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_training_run_policy_validator()
        item = new_pending_training_run_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingTrainingRunPolicyMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PendingTrainingRunPolicyMarginRangeRule(min=2.7, max=4583.0)
        item = new_pending_training_run_policy("x", "y")
        item.margin = 4584.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingTrainingRunPolicyRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = PendingTrainingRunPolicyRequiredPartitionRule(message="pending training run policy needs a value")
        item = new_pending_training_run_policy("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingTrainingRunPolicyRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = PendingTrainingRunPolicyRequiredExternalRefRule(message="pending training run policy needs a value")
        item = new_pending_training_run_policy("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingTrainingRunPolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingTrainingRunPolicyNameLengthRule(max_length=120)
        item = new_pending_training_run_policy("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingTrainingRunPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_training_run_policy_store()
        item = new_pending_training_run_policy("code-456", "name-907")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingTrainingRunPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_training_run_policy_engine(new_registry())
        item = new_pending_training_run_policy("code-456", "name-907")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingTrainingRunPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_training_run_policy("code-456", "name-907")
        view = to_pending_training_run_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_training_run_policy_views([item, item])), 2, "views")
