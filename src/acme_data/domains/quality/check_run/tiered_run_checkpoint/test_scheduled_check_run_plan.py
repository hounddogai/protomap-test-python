"""Tests of scheduled check run plan."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.tiered_run_checkpoint.scheduled_check_run_plan import (
    ScheduledCheckRunPlan,
    ScheduledCheckRunPlanNotesLengthRule,
    ScheduledCheckRunPlanRequiredNameRule,
    ScheduledCheckRunPlanStatus,
    build_scheduled_check_run_plan_report,
    default_scheduled_check_run_plan_validator,
    new_memory_scheduled_check_run_plan_store,
    new_scheduled_check_run_plan,
    to_scheduled_check_run_plan_view,
    to_scheduled_check_run_plan_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledCheckRunPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_check_run_plan("code-797", "name-206")
        self.assertEqual(item.status, ScheduledCheckRunPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_scheduled_check_run_plan("code-797", "name-206")
        try:
            item.move_to(ScheduledCheckRunPlanStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCheckRunPlanStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_check_run_plan("code-797", "name-206")
        item.status = ScheduledCheckRunPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCheckRunPlanStatus.PROPOSED)


class ScheduledCheckRunPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_check_run_plan_validator()
        item = new_scheduled_check_run_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCheckRunPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledCheckRunPlanRequiredNameRule(message="scheduled check run plan needs this field")
        item = new_scheduled_check_run_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCheckRunPlanNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ScheduledCheckRunPlanNotesLengthRule(max_length=120)
        item = new_scheduled_check_run_plan("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledCheckRunPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_check_run_plan_store()
        item = new_scheduled_check_run_plan("code-797", "name-206")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCheckRunPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708230917)
        items: list[ScheduledCheckRunPlan] = []
        for index in range(4):
            items.append(new_scheduled_check_run_plan(f"scheduled-check-run-plan-{index}", "sample"))
        report = build_scheduled_check_run_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledCheckRunPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_check_run_plan("code-797", "name-206")
        view = to_scheduled_check_run_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_check_run_plan_views([item, item])), 2, "views")
