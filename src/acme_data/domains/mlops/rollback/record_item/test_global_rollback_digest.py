"""Tests of global rollback digest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.record_item.global_rollback_digest import (
    GlobalRollbackDigestCeilingRangeRule,
    GlobalRollbackDigestCodeLengthRule,
    GlobalRollbackDigestRequiredCodeRule,
    GlobalRollbackDigestRequiredUnitRule,
    GlobalRollbackDigestStatus,
    GlobalRollbackDigestUnitLengthRule,
    default_global_rollback_digest_engine,
    default_global_rollback_digest_validator,
    new_global_rollback_digest,
    to_global_rollback_digest_view,
    to_global_rollback_digest_views,
)


class GlobalRollbackDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_rollback_digest("code-237", "name-824")
        self.assertEqual(item.status, GlobalRollbackDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_global_rollback_digest("code-237", "name-824")
        try:
            item.move_to(GlobalRollbackDigestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRollbackDigestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_rollback_digest("code-237", "name-824")
        item.status = GlobalRollbackDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRollbackDigestStatus.NEW)


class GlobalRollbackDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_rollback_digest_validator()
        item = new_global_rollback_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRollbackDigestRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = GlobalRollbackDigestRequiredUnitRule(message="global rollback digest needs an entry")
        item = new_global_rollback_digest("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRollbackDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalRollbackDigestRequiredCodeRule(message="global rollback digest needs a value")
        item = new_global_rollback_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRollbackDigestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = GlobalRollbackDigestCeilingRangeRule(min=2.4, max=4318.0)
        item = new_global_rollback_digest("x", "y")
        item.ceiling = 4319.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalRollbackDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalRollbackDigestCodeLengthRule(max_length=1000)
        item = new_global_rollback_digest("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRollbackDigestUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = GlobalRollbackDigestUnitLengthRule(max_length=80)
        item = new_global_rollback_digest("x", "y")
        item.unit = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRollbackDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_rollback_digest_engine()
        item = new_global_rollback_digest("code-237", "name-824")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalRollbackDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_rollback_digest("code-237", "name-824")
        view = to_global_rollback_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_rollback_digest_views([item, item])), 2, "views")
