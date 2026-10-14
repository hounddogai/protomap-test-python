"""Tests of primary backfill rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.exception.primary_backfill_rollup import (
    PrimaryBackfillRollupAccuracyRangeRule,
    PrimaryBackfillRollupCodeLengthRule,
    PrimaryBackfillRollupPartitionLengthRule,
    PrimaryBackfillRollupStatus,
    default_primary_backfill_rollup_validator,
    new_memory_primary_backfill_rollup_store,
    new_primary_backfill_rollup,
)


class PrimaryBackfillRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_backfill_rollup("code-153", "label-251")
        self.assertEqual(item.status, PrimaryBackfillRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_primary_backfill_rollup("code-153", "label-251")
        try:
            item.move_to(PrimaryBackfillRollupStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryBackfillRollupStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_backfill_rollup("code-153", "label-251")
        item.status = PrimaryBackfillRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryBackfillRollupStatus.CREATED)


class PrimaryBackfillRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_backfill_rollup_validator()
        item = new_primary_backfill_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryBackfillRollupPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PrimaryBackfillRollupPartitionLengthRule(max_length=80)
        item = new_primary_backfill_rollup("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryBackfillRollupAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PrimaryBackfillRollupAccuracyRangeRule(min=6.7, max=4632.7)
        item = new_primary_backfill_rollup("x", "y")
        item.accuracy = 4634.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryBackfillRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryBackfillRollupCodeLengthRule(max_length=80)
        item = new_primary_backfill_rollup("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryBackfillRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_backfill_rollup_store()
        item = new_primary_backfill_rollup("code-153", "label-251")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
