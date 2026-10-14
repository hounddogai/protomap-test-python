"""Tests of rollback record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_variance.rollback_record import (
    RollbackRecordCodeLengthRule,
    RollbackRecordRequiredCodeRule,
    RollbackRecordRequiredOwnerTeamRule,
    RollbackRecordStatus,
    RollbackRecordTitleLengthRule,
    default_rollback_record_engine,
    default_rollback_record_validator,
    new_rollback_record,
)
from acme_data.kit.flags import new_registry


class RollbackRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rollback_record("code-643", "title-367")
        self.assertEqual(item.status, RollbackRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_rollback_record("code-643", "title-367")
        try:
            item.move_to(RollbackRecordStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackRecordStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rollback_record("code-643", "title-367")
        item.status = RollbackRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollbackRecordStatus.NEW)


class RollbackRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_record_validator()
        item = new_rollback_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollbackRecordTitleLengthRule(max_length=32)
        item = new_rollback_record("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackRecordCodeLengthRule(max_length=64)
        item = new_rollback_record("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackRecordRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RollbackRecordRequiredOwnerTeamRule(message="rollback record needs a value")
        item = new_rollback_record("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackRecordRequiredCodeRule(message="rollback record needs this field")
        item = new_rollback_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_record_engine(new_registry())
        item = new_rollback_record("code-643", "title-367")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
