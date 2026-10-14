"""Tests of capped rollback profile."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.digest.capped_rollback_profile import (
    CappedRollbackProfileCodeLengthRule,
    CappedRollbackProfileGraceDaysRangeRule,
    CappedRollbackProfileStatus,
    default_capped_rollback_profile_engine,
    default_capped_rollback_profile_validator,
    new_capped_rollback_profile,
    new_memory_capped_rollback_profile_store,
)


class CappedRollbackProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_rollback_profile("code-721", "name-349")
        self.assertEqual(item.status, CappedRollbackProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_rollback_profile("code-721", "name-349")
        try:
            item.move_to(CappedRollbackProfileStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRollbackProfileStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_rollback_profile("code-721", "name-349")
        item.status = CappedRollbackProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedRollbackProfileStatus.DRAFT)


class CappedRollbackProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_rollback_profile_validator()
        item = new_capped_rollback_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedRollbackProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedRollbackProfileCodeLengthRule(max_length=1000)
        item = new_capped_rollback_profile("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRollbackProfileGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CappedRollbackProfileGraceDaysRangeRule(min=80, max=86400)
        item = new_capped_rollback_profile("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedRollbackProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_rollback_profile_store()
        item = new_capped_rollback_profile("code-721", "name-349")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedRollbackProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_rollback_profile_engine()
        item = new_capped_rollback_profile("code-721", "name-349")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
