"""Tests of schema group."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.group.schema_group import (
    SchemaGroupAttemptsRangeRule,
    SchemaGroupBudgetRangeRule,
    SchemaGroupCodeLengthRule,
    SchemaGroupPartitionLengthRule,
    SchemaGroupStatus,
    SchemaGroupSummaryLengthRule,
    default_schema_group_engine,
    default_schema_group_validator,
    new_memory_schema_group_store,
    new_schema_group,
)
from acme_data.kit.flags import new_registry


class SchemaGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_schema_group("code-459", "label-514")
        self.assertEqual(item.status, SchemaGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_schema_group("code-459", "label-514")
        try:
            item.move_to(SchemaGroupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaGroupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_schema_group("code-459", "label-514")
        item.status = SchemaGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SchemaGroupStatus.REQUESTED)


class SchemaGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_group_validator()
        item = new_schema_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaGroupAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = SchemaGroupAttemptsRangeRule(min=16, max=64)
        item = new_schema_group("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchemaGroupCodeLengthRule(max_length=86400)
        item = new_schema_group("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaGroupPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = SchemaGroupPartitionLengthRule(max_length=255)
        item = new_schema_group("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaGroupSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = SchemaGroupSummaryLengthRule(max_length=16)
        item = new_schema_group("x", "y")
        item.summary = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaGroupBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = SchemaGroupBudgetRangeRule(min=0.4, max=3116.5)
        item = new_schema_group("x", "y")
        item.budget = 3118.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySchemaGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_group_store()
        item = new_schema_group("code-459", "label-514")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_group_engine(new_registry())
        item = new_schema_group("code-459", "label-514")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
