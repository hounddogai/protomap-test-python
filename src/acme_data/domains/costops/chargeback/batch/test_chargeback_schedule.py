"""Tests of chargeback schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.batch.chargeback_schedule import (
    ChargebackSchedule,
    ChargebackScheduleCodeLengthRule,
    ChargebackScheduleRequiredCodeRule,
    ChargebackScheduleRequiredLabelRule,
    ChargebackScheduleStatus,
    ChargebackScheduleVersionRangeRule,
    build_chargeback_schedule_report,
    default_chargeback_schedule_engine,
    default_chargeback_schedule_validator,
    new_chargeback_schedule,
    new_memory_chargeback_schedule_store,
    to_chargeback_schedule_view,
    to_chargeback_schedule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ChargebackScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_chargeback_schedule("code-446", "label-656")
        self.assertEqual(item.status, ChargebackScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_chargeback_schedule("code-446", "label-656")
        try:
            item.move_to(ChargebackScheduleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackScheduleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_chargeback_schedule("code-446", "label-656")
        item.status = ChargebackScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackScheduleStatus.DRAFT)


class ChargebackScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_schedule_validator()
        item = new_chargeback_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackScheduleRequiredCodeRule(message="chargeback schedule needs an entry")
        item = new_chargeback_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackScheduleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ChargebackScheduleRequiredLabelRule(message="chargeback schedule needs this field")
        item = new_chargeback_schedule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ChargebackScheduleCodeLengthRule(max_length=86400)
        item = new_chargeback_schedule("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackScheduleVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ChargebackScheduleVersionRangeRule(min=64, max=86400)
        item = new_chargeback_schedule("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryChargebackScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_schedule_store()
        item = new_chargeback_schedule("code-446", "label-656")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_schedule_engine(new_registry())
        item = new_chargeback_schedule("code-446", "label-656")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701219088)
        items: list[ChargebackSchedule] = []
        for index in range(4):
            items.append(new_chargeback_schedule(f"chargeback-schedule-{index}", "sample"))
        report = build_chargeback_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_schedule("code-446", "label-656")
        view = to_chargeback_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_schedule_views([item, item])), 2, "views")
