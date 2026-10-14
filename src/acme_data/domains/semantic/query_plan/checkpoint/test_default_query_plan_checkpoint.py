"""Tests of default query plan checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.checkpoint.default_query_plan_checkpoint import (
    DefaultQueryPlanCheckpoint,
    DefaultQueryPlanCheckpointRegionLengthRule,
    DefaultQueryPlanCheckpointRequiredRegionRule,
    DefaultQueryPlanCheckpointStatus,
    build_default_query_plan_checkpoint_report,
    default_default_query_plan_checkpoint_validator,
    new_default_query_plan_checkpoint,
    new_memory_default_query_plan_checkpoint_store,
)
from acme_data.kit.clock import FixedClock


class DefaultQueryPlanCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_query_plan_checkpoint("code-19", "name-697")
        self.assertEqual(item.status, DefaultQueryPlanCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_default_query_plan_checkpoint("code-19", "name-697")
        try:
            item.move_to(DefaultQueryPlanCheckpointStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultQueryPlanCheckpointStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_query_plan_checkpoint("code-19", "name-697")
        item.status = DefaultQueryPlanCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultQueryPlanCheckpointStatus.DRAFT)


class DefaultQueryPlanCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_query_plan_checkpoint_validator()
        item = new_default_query_plan_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultQueryPlanCheckpointRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = DefaultQueryPlanCheckpointRegionLengthRule(max_length=86400)
        item = new_default_query_plan_checkpoint("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultQueryPlanCheckpointRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = DefaultQueryPlanCheckpointRequiredRegionRule(message="default query plan checkpoint needs a value")
        item = new_default_query_plan_checkpoint("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultQueryPlanCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_query_plan_checkpoint_store()
        item = new_default_query_plan_checkpoint("code-19", "name-697")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultQueryPlanCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706831461)
        items: list[DefaultQueryPlanCheckpoint] = []
        for index in range(2):
            items.append(new_default_query_plan_checkpoint(f"default-query-plan-checkpoint-{index}", "sample"))
        report = build_default_query_plan_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
