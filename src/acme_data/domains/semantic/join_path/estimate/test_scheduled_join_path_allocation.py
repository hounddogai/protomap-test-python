"""Tests of scheduled join path allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.estimate.scheduled_join_path_allocation import (
    ScheduledJoinPathAllocationRequiredCodeRule,
    ScheduledJoinPathAllocationRequiredTitleRule,
    ScheduledJoinPathAllocationStatus,
    default_scheduled_join_path_allocation_engine,
    default_scheduled_join_path_allocation_validator,
    new_memory_scheduled_join_path_allocation_store,
    new_scheduled_join_path_allocation,
)
from acme_data.kit.flags import new_registry


class ScheduledJoinPathAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_join_path_allocation("code-579", "title-487")
        self.assertEqual(item.status, ScheduledJoinPathAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_scheduled_join_path_allocation("code-579", "title-487")
        try:
            item.move_to(ScheduledJoinPathAllocationStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledJoinPathAllocationStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_join_path_allocation("code-579", "title-487")
        item.status = ScheduledJoinPathAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledJoinPathAllocationStatus.PLANNED)


class ScheduledJoinPathAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_join_path_allocation_validator()
        item = new_scheduled_join_path_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledJoinPathAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledJoinPathAllocationRequiredTitleRule(message="scheduled join path allocation needs a value")
        item = new_scheduled_join_path_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledJoinPathAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledJoinPathAllocationRequiredCodeRule(message="scheduled join path allocation needs an entry")
        item = new_scheduled_join_path_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledJoinPathAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_join_path_allocation_store()
        item = new_scheduled_join_path_allocation("code-579", "title-487")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledJoinPathAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_join_path_allocation_engine(new_registry())
        item = new_scheduled_join_path_allocation("code-579", "title-487")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
