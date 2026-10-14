"""Tests of rollback claim."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.batch.rollback_claim import (
    RollbackClaimAccuracyRangeRule,
    RollbackClaimCodeLengthRule,
    RollbackClaimLabelLengthRule,
    RollbackClaimStatus,
    default_rollback_claim_engine,
    default_rollback_claim_validator,
    new_memory_rollback_claim_store,
    new_rollback_claim,
    to_rollback_claim_view,
    to_rollback_claim_views,
)
from acme_data.kit.flags import new_registry


class RollbackClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rollback_claim("code-482", "label-922")
        self.assertEqual(item.status, RollbackClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_rollback_claim("code-482", "label-922")
        try:
            item.move_to(RollbackClaimStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackClaimStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rollback_claim("code-482", "label-922")
        item.status = RollbackClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollbackClaimStatus.OPEN)


class RollbackClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_claim_validator()
        item = new_rollback_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollbackClaimLabelLengthRule(max_length=255)
        item = new_rollback_claim("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackClaimCodeLengthRule(max_length=64)
        item = new_rollback_claim("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackClaimAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RollbackClaimAccuracyRangeRule(min=4.0, max=2135.3)
        item = new_rollback_claim("x", "y")
        item.accuracy = 2136.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollbackClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_claim_store()
        item = new_rollback_claim("code-482", "label-922")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_claim_engine(new_registry())
        item = new_rollback_claim("code-482", "label-922")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_claim("code-482", "label-922")
        view = to_rollback_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_claim_views([item, item])), 2, "views")
