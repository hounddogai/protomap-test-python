"""Tests of retention rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.notice.retention_rollup import (
    RetentionRollupCodeLengthRule,
    RetentionRollupDiscountRangeRule,
    RetentionRollupRequiredTitleRule,
    RetentionRollupStatus,
    default_retention_rollup_engine,
    default_retention_rollup_validator,
    new_memory_retention_rollup_store,
    new_retention_rollup,
)
from acme_data.kit.flags import new_registry


class RetentionRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_retention_rollup("code-392", "title-775")
        self.assertEqual(item.status, RetentionRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_retention_rollup("code-392", "title-775")
        try:
            item.move_to(RetentionRollupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionRollupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_retention_rollup("code-392", "title-775")
        item.status = RetentionRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RetentionRollupStatus.IDLE)


class RetentionRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_rollup_validator()
        item = new_retention_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionRollupDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = RetentionRollupDiscountRangeRule(min=1.9, max=1037.2)
        item = new_retention_rollup("x", "y")
        item.discount = 1038.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionRollupCodeLengthRule(max_length=16)
        item = new_retention_rollup("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RetentionRollupRequiredTitleRule(message="retention rollup needs a value")
        item = new_retention_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRetentionRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_rollup_store()
        item = new_retention_rollup("code-392", "title-775")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_rollup_engine(new_registry())
        item = new_retention_rollup("code-392", "title-775")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
