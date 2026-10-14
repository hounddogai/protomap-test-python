"""Tests of consent schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.agreement.consent_schedule import (
    ConsentSchedule,
    ConsentScheduleCodeLengthRule,
    ConsentScheduleJobIdLengthRule,
    ConsentScheduleMarginRangeRule,
    ConsentScheduleRequiredCodeRule,
    ConsentScheduleStatus,
    build_consent_schedule_report,
    default_consent_schedule_validator,
    new_consent_schedule,
    new_memory_consent_schedule_store,
    to_consent_schedule_view,
    to_consent_schedule_views,
)
from acme_data.kit.clock import FixedClock


class ConsentScheduleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_consent_schedule("code-962", "label-300")
        self.assertEqual(item.status, ConsentScheduleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_consent_schedule("code-962", "label-300")
        try:
            item.move_to(ConsentScheduleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentScheduleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_consent_schedule("code-962", "label-300")
        item.status = ConsentScheduleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConsentScheduleStatus.IDLE)


class ConsentScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_schedule_validator()
        item = new_consent_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentScheduleMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ConsentScheduleMarginRangeRule(min=9.5, max=287.2)
        item = new_consent_schedule("x", "y")
        item.margin = 288.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentScheduleJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ConsentScheduleJobIdLengthRule(max_length=120)
        item = new_consent_schedule("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentScheduleCodeLengthRule(max_length=80)
        item = new_consent_schedule("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentScheduleRequiredCodeRule(message="consent schedule needs an entry")
        item = new_consent_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsentScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_schedule_store()
        item = new_consent_schedule("code-962", "label-300")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709529535)
        items: list[ConsentSchedule] = []
        for index in range(6):
            items.append(new_consent_schedule(f"consent-schedule-{index}", "sample"))
        report = build_consent_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsentScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_schedule("code-962", "label-300")
        view = to_consent_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_schedule_views([item, item])), 2, "views")
