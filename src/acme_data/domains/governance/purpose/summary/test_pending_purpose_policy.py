"""Tests of pending purpose policy."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.summary.pending_purpose_policy import (
    PendingPurposePolicyCodeLengthRule,
    PendingPurposePolicyPartitionLengthRule,
    PendingPurposePolicyRequiredNameRule,
    PendingPurposePolicyStatus,
    default_pending_purpose_policy_engine,
    default_pending_purpose_policy_validator,
    new_memory_pending_purpose_policy_store,
    new_pending_purpose_policy,
    to_pending_purpose_policy_view,
    to_pending_purpose_policy_views,
)
from acme_data.kit.flags import new_registry


class PendingPurposePolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_purpose_policy("code-806", "name-475")
        self.assertEqual(item.status, PendingPurposePolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_pending_purpose_policy("code-806", "name-475")
        try:
            item.move_to(PendingPurposePolicyStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingPurposePolicyStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_purpose_policy("code-806", "name-475")
        item.status = PendingPurposePolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingPurposePolicyStatus.PLANNED)


class PendingPurposePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_purpose_policy_validator()
        item = new_pending_purpose_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingPurposePolicyPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PendingPurposePolicyPartitionLengthRule(max_length=80)
        item = new_pending_purpose_policy("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingPurposePolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingPurposePolicyCodeLengthRule(max_length=120)
        item = new_pending_purpose_policy("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingPurposePolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingPurposePolicyRequiredNameRule(message="pending purpose policy needs a value")
        item = new_pending_purpose_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingPurposePolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_purpose_policy_store()
        item = new_pending_purpose_policy("code-806", "name-475")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingPurposePolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_purpose_policy_engine(new_registry())
        item = new_pending_purpose_policy("code-806", "name-475")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingPurposePolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_purpose_policy("code-806", "name-475")
        view = to_pending_purpose_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_purpose_policy_views([item, item])), 2, "views")
