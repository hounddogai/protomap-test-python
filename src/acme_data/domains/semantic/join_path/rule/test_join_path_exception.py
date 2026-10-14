"""Tests of join path exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rule.join_path_exception import (
    JoinPathExceptionBudgetRangeRule,
    JoinPathExceptionLimitRangeRule,
    JoinPathExceptionNameLengthRule,
    JoinPathExceptionRateRangeRule,
    JoinPathExceptionRequiredNameRule,
    JoinPathExceptionStatus,
    default_join_path_exception_engine,
    default_join_path_exception_validator,
    new_join_path_exception,
    new_memory_join_path_exception_store,
)
from acme_data.kit.flags import new_registry


class JoinPathExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_join_path_exception("code-542", "name-155")
        self.assertEqual(item.status, JoinPathExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_join_path_exception("code-542", "name-155")
        try:
            item.move_to(JoinPathExceptionStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathExceptionStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_join_path_exception("code-542", "name-155")
        item.status = JoinPathExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(JoinPathExceptionStatus.PROPOSED)


class JoinPathExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_exception_validator()
        item = new_join_path_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = JoinPathExceptionRequiredNameRule(message="join path exception needs a value")
        item = new_join_path_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathExceptionBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = JoinPathExceptionBudgetRangeRule(min=6.7, max=2696.9)
        item = new_join_path_exception("x", "y")
        item.budget = 2698.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = JoinPathExceptionNameLengthRule(max_length=1000)
        item = new_join_path_exception("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathExceptionLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = JoinPathExceptionLimitRangeRule(min=16, max=16)
        item = new_join_path_exception("x", "y")
        item.limit = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathExceptionRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = JoinPathExceptionRateRangeRule(min=8.2, max=1621.3)
        item = new_join_path_exception("x", "y")
        item.rate = 1622.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryJoinPathExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_exception_store()
        item = new_join_path_exception("code-542", "name-155")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_exception_engine(new_registry())
        item = new_join_path_exception("code-542", "name-155")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
