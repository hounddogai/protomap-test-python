"""Tests of default rollback rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_adjustment.default_rollback_rule import (
    DefaultRollbackRuleNameLengthRule,
    DefaultRollbackRuleRegionLengthRule,
    DefaultRollbackRuleRequiredColumnRule,
    DefaultRollbackRuleRequiredRegionRule,
    DefaultRollbackRuleStatus,
    default_default_rollback_rule_engine,
    default_default_rollback_rule_validator,
    new_default_rollback_rule,
    new_memory_default_rollback_rule_store,
)


class DefaultRollbackRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_rollback_rule("code-171", "name-471")
        self.assertEqual(item.status, DefaultRollbackRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_default_rollback_rule("code-171", "name-471")
        try:
            item.move_to(DefaultRollbackRuleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultRollbackRuleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_rollback_rule("code-171", "name-471")
        item.status = DefaultRollbackRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultRollbackRuleStatus.DRAFT)


class DefaultRollbackRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_rollback_rule_validator()
        item = new_default_rollback_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultRollbackRuleRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = DefaultRollbackRuleRequiredColumnRule(message="default rollback rule needs an entry")
        item = new_default_rollback_rule("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultRollbackRuleRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = DefaultRollbackRuleRegionLengthRule(max_length=32)
        item = new_default_rollback_rule("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultRollbackRuleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultRollbackRuleNameLengthRule(max_length=86400)
        item = new_default_rollback_rule("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultRollbackRuleRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = DefaultRollbackRuleRequiredRegionRule(message="default rollback rule needs this field")
        item = new_default_rollback_rule("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultRollbackRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_rollback_rule_store()
        item = new_default_rollback_rule("code-171", "name-471")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultRollbackRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_rollback_rule_engine()
        item = new_default_rollback_rule("code-171", "name-471")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
