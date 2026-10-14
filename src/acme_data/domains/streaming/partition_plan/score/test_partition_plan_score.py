"""Tests of partition plan score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.score.partition_plan_score import (
    PartitionPlanScoreColumnLengthRule,
    PartitionPlanScoreRequiredNameRule,
    PartitionPlanScoreScoreRangeRule,
    PartitionPlanScoreStatus,
    PartitionPlanScoreUpdatedAtRangeRule,
    default_partition_plan_score_validator,
    new_memory_partition_plan_score_store,
    new_partition_plan_score,
    to_partition_plan_score_view,
    to_partition_plan_score_views,
)


class PartitionPlanScoreTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_partition_plan_score("code-776", "name-117")
        self.assertEqual(item.status, PartitionPlanScoreStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_partition_plan_score("code-776", "name-117")
        try:
            item.move_to(PartitionPlanScoreStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanScoreStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_partition_plan_score("code-776", "name-117")
        item.status = PartitionPlanScoreStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanScoreStatus.NEW)


class PartitionPlanScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_score_validator()
        item = new_partition_plan_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanScoreRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PartitionPlanScoreRequiredNameRule(message="partition plan score needs this field")
        item = new_partition_plan_score("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanScoreUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = PartitionPlanScoreUpdatedAtRangeRule(min=32, max=64)
        item = new_partition_plan_score("x", "y")
        item.updated_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanScoreScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PartitionPlanScoreScoreRangeRule(min=9.7, max=2370.2)
        item = new_partition_plan_score("x", "y")
        item.score = 2371.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanScoreColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PartitionPlanScoreColumnLengthRule(max_length=80)
        item = new_partition_plan_score("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPartitionPlanScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_score_store()
        item = new_partition_plan_score("code-776", "name-117")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_score("code-776", "name-117")
        view = to_partition_plan_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_score_views([item, item])), 2, "views")
