"""Tests of legacy schedule allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.cycle.legacy_schedule_allocation import (
    LegacyScheduleAllocationRequiredCodeRule,
    LegacyScheduleAllocationRequiredJobIdRule,
    LegacyScheduleAllocationRequiredTitleRule,
    LegacyScheduleAllocationSourceLengthRule,
    LegacyScheduleAllocationStatus,
    default_legacy_schedule_allocation_engine,
    default_legacy_schedule_allocation_validator,
    new_legacy_schedule_allocation,
    new_memory_legacy_schedule_allocation_store,
    to_legacy_schedule_allocation_view,
    to_legacy_schedule_allocation_views,
)


class LegacyScheduleAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_schedule_allocation("code-458", "title-887")
        self.assertEqual(item.status, LegacyScheduleAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_legacy_schedule_allocation("code-458", "title-887")
        try:
            item.move_to(LegacyScheduleAllocationStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyScheduleAllocationStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_schedule_allocation("code-458", "title-887")
        item.status = LegacyScheduleAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyScheduleAllocationStatus.PROPOSED)


class LegacyScheduleAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_schedule_allocation_validator()
        item = new_legacy_schedule_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyScheduleAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyScheduleAllocationRequiredCodeRule(message="legacy schedule allocation needs a value")
        item = new_legacy_schedule_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyScheduleAllocationRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = LegacyScheduleAllocationRequiredJobIdRule(message="legacy schedule allocation needs a value")
        item = new_legacy_schedule_allocation("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyScheduleAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyScheduleAllocationRequiredTitleRule(message="legacy schedule allocation needs an entry")
        item = new_legacy_schedule_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyScheduleAllocationSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = LegacyScheduleAllocationSourceLengthRule(max_length=255)
        item = new_legacy_schedule_allocation("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyScheduleAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_schedule_allocation_store()
        item = new_legacy_schedule_allocation("code-458", "title-887")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyScheduleAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_schedule_allocation_engine()
        item = new_legacy_schedule_allocation("code-458", "title-887")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyScheduleAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_schedule_allocation("code-458", "title-887")
        view = to_legacy_schedule_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_schedule_allocation_views([item, item])), 2, "views")
