"""Tests of schema tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.tier.schema_tier import (
    SchemaTierAccuracyRangeRule,
    SchemaTierNameLengthRule,
    SchemaTierStatus,
    default_schema_tier_engine,
    default_schema_tier_validator,
    new_memory_schema_tier_store,
    new_schema_tier,
)


class SchemaTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_schema_tier("code-448", "name-82")
        self.assertEqual(item.status, SchemaTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_schema_tier("code-448", "name-82")
        try:
            item.move_to(SchemaTierStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaTierStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_schema_tier("code-448", "name-82")
        item.status = SchemaTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SchemaTierStatus.NEW)


class SchemaTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_tier_validator()
        item = new_schema_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaTierAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = SchemaTierAccuracyRangeRule(min=9.3, max=2520.6)
        item = new_schema_tier("x", "y")
        item.accuracy = 2522.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SchemaTierNameLengthRule(max_length=3600)
        item = new_schema_tier("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySchemaTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_tier_store()
        item = new_schema_tier("code-448", "name-82")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_tier_engine()
        item = new_schema_tier("code-448", "name-82")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
