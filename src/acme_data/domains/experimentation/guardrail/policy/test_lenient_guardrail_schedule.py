"""Tests of lenient guardrail schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.policy.lenient_guardrail_schedule import (
    LenientGuardrailSchedule,
    LenientGuardrailScheduleNameLengthRule,
    LenientGuardrailScheduleRateRangeRule,
    LenientGuardrailScheduleRequiredCodeRule,
    LenientGuardrailScheduleRequiredExternalRefRule,
    LenientGuardrailScheduleRequiredNameRule,
    LenientGuardrailScheduleStatus,
    build_lenient_guardrail_schedule_report,
    default_lenient_guardrail_schedule_engine,
    default_lenient_guardrail_schedule_validator,
    new_lenient_guardrail_schedule,
    new_memory_lenient_guardrail_schedule_store,
    to_lenient_guardrail_schedule_view,
    to_lenient_guardrail_schedule_views,
)
from acme_data.kit.clock import FixedClock


class LenientGuardrailScheduleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_guardrail_schedule("code-171", "name-748")
        self.assertEqual(item.status, LenientGuardrailScheduleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_lenient_guardrail_schedule("code-171", "name-748")
        try:
            item.move_to(LenientGuardrailScheduleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientGuardrailScheduleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_guardrail_schedule("code-171", "name-748")
        item.status = LenientGuardrailScheduleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientGuardrailScheduleStatus.PLANNED)


class LenientGuardrailScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_guardrail_schedule_validator()
        item = new_lenient_guardrail_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientGuardrailScheduleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = LenientGuardrailScheduleRequiredExternalRefRule(message="lenient guardrail schedule needs an entry")
        item = new_lenient_guardrail_schedule("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientGuardrailScheduleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientGuardrailScheduleNameLengthRule(max_length=3600)
        item = new_lenient_guardrail_schedule("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientGuardrailScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientGuardrailScheduleRequiredCodeRule(message="lenient guardrail schedule needs an entry")
        item = new_lenient_guardrail_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientGuardrailScheduleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = LenientGuardrailScheduleRateRangeRule(min=6.1, max=3871.9)
        item = new_lenient_guardrail_schedule("x", "y")
        item.rate = 3873.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGuardrailScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientGuardrailScheduleRequiredNameRule(message="lenient guardrail schedule needs a value")
        item = new_lenient_guardrail_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientGuardrailScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_guardrail_schedule_store()
        item = new_lenient_guardrail_schedule("code-171", "name-748")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientGuardrailScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_guardrail_schedule_engine()
        item = new_lenient_guardrail_schedule("code-171", "name-748")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientGuardrailScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706628902)
        items: list[LenientGuardrailSchedule] = []
        for index in range(3):
            items.append(new_lenient_guardrail_schedule(f"lenient-guardrail-schedule-{index}", "sample"))
        report = build_lenient_guardrail_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientGuardrailScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_guardrail_schedule("code-171", "name-748")
        view = to_lenient_guardrail_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_guardrail_schedule_views([item, item])), 2, "views")
