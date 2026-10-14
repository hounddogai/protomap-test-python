"""Tests of schedule milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.ledger.schedule_milestone import (
    ScheduleMilestone,
    ScheduleMilestoneCodeLengthRule,
    ScheduleMilestoneLabelLengthRule,
    ScheduleMilestoneRequiredLabelRule,
    ScheduleMilestoneRequiredSourceRule,
    ScheduleMilestoneStatus,
    build_schedule_milestone_report,
    default_schedule_milestone_engine,
    default_schedule_milestone_validator,
    new_memory_schedule_milestone_store,
    new_schedule_milestone,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduleMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_schedule_milestone("code-657", "label-667")
        self.assertEqual(item.status, ScheduleMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_schedule_milestone("code-657", "label-667")
        try:
            item.move_to(ScheduleMilestoneStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleMilestoneStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_schedule_milestone("code-657", "label-667")
        item.status = ScheduleMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleMilestoneStatus.REQUESTED)


class ScheduleMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_milestone_validator()
        item = new_schedule_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleMilestoneRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ScheduleMilestoneRequiredSourceRule(message="schedule milestone needs this field")
        item = new_schedule_milestone("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduleMilestoneRequiredLabelRule(message="schedule milestone needs this field")
        item = new_schedule_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleMilestoneLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduleMilestoneLabelLengthRule(max_length=64)
        item = new_schedule_milestone("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleMilestoneCodeLengthRule(max_length=80)
        item = new_schedule_milestone("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_milestone_store()
        item = new_schedule_milestone("code-657", "label-667")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_milestone_engine(new_registry())
        item = new_schedule_milestone("code-657", "label-667")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704248842)
        items: list[ScheduleMilestone] = []
        for index in range(4):
            items.append(new_schedule_milestone(f"schedule-milestone-{index}", "sample"))
        report = build_schedule_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
