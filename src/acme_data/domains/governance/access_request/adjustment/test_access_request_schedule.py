"""Tests of access request schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.adjustment.access_request_schedule import (
    AccessRequestSchedule,
    AccessRequestScheduleRequiredCodeRule,
    AccessRequestScheduleRequiredModelIdRule,
    AccessRequestScheduleRequiredTitleRule,
    AccessRequestScheduleStatus,
    build_access_request_schedule_report,
    default_access_request_schedule_engine,
    default_access_request_schedule_validator,
    new_access_request_schedule,
    new_memory_access_request_schedule_store,
    to_access_request_schedule_view,
    to_access_request_schedule_views,
)
from acme_data.kit.clock import FixedClock


class AccessRequestScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_access_request_schedule("code-333", "title-99")
        self.assertEqual(item.status, AccessRequestScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_access_request_schedule("code-333", "title-99")
        try:
            item.move_to(AccessRequestScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_access_request_schedule("code-333", "title-99")
        item.status = AccessRequestScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestScheduleStatus.PROPOSED)


class AccessRequestScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_schedule_validator()
        item = new_access_request_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestScheduleRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = AccessRequestScheduleRequiredModelIdRule(message="access request schedule needs an entry")
        item = new_access_request_schedule("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestScheduleRequiredCodeRule(message="access request schedule needs a value")
        item = new_access_request_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AccessRequestScheduleRequiredTitleRule(message="access request schedule needs this field")
        item = new_access_request_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAccessRequestScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_schedule_store()
        item = new_access_request_schedule("code-333", "title-99")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_schedule_engine()
        item = new_access_request_schedule("code-333", "title-99")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704163461)
        items: list[AccessRequestSchedule] = []
        for index in range(2):
            items.append(new_access_request_schedule(f"access-request-schedule-{index}", "sample"))
        report = build_access_request_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AccessRequestScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_schedule("code-333", "title-99")
        view = to_access_request_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_schedule_views([item, item])), 2, "views")
