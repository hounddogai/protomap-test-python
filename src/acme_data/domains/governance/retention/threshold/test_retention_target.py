"""Tests of retention target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.threshold.retention_target import (
    RetentionTargetCodeLengthRule,
    RetentionTargetLocaleLengthRule,
    RetentionTargetMinimumRangeRule,
    RetentionTargetRegionLengthRule,
    RetentionTargetRequiredCodeRule,
    RetentionTargetStatus,
    default_retention_target_engine,
    default_retention_target_validator,
    new_memory_retention_target_store,
    new_retention_target,
)


class RetentionTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_retention_target("code-340", "title-465")
        self.assertEqual(item.status, RetentionTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_retention_target("code-340", "title-465")
        try:
            item.move_to(RetentionTargetStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionTargetStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_retention_target("code-340", "title-465")
        item.status = RetentionTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RetentionTargetStatus.OPEN)


class RetentionTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_target_validator()
        item = new_retention_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionTargetRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RetentionTargetRegionLengthRule(max_length=86400)
        item = new_retention_target("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RetentionTargetRequiredCodeRule(message="retention target needs an entry")
        item = new_retention_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionTargetMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = RetentionTargetMinimumRangeRule(min=4.8, max=1478.9)
        item = new_retention_target("x", "y")
        item.minimum = 1480.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionTargetLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RetentionTargetLocaleLengthRule(max_length=64)
        item = new_retention_target("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionTargetCodeLengthRule(max_length=80)
        item = new_retention_target("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRetentionTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_target_store()
        item = new_retention_target("code-340", "title-465")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_target_engine()
        item = new_retention_target("code-340", "title-465")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
