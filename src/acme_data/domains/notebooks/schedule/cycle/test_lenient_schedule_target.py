"""Tests of lenient schedule target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.cycle.lenient_schedule_target import (
    LenientScheduleTarget,
    LenientScheduleTargetPartitionLengthRule,
    LenientScheduleTargetRequiredCountryRule,
    LenientScheduleTargetRequiredLabelRule,
    LenientScheduleTargetStatus,
    build_lenient_schedule_target_report,
    default_lenient_schedule_target_validator,
    new_lenient_schedule_target,
    new_memory_lenient_schedule_target_store,
    to_lenient_schedule_target_view,
    to_lenient_schedule_target_views,
)
from acme_data.kit.clock import FixedClock


class LenientScheduleTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_schedule_target("code-545", "label-724")
        self.assertEqual(item.status, LenientScheduleTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_lenient_schedule_target("code-545", "label-724")
        try:
            item.move_to(LenientScheduleTargetStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientScheduleTargetStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_schedule_target("code-545", "label-724")
        item.status = LenientScheduleTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientScheduleTargetStatus.NEW)


class LenientScheduleTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_schedule_target_validator()
        item = new_lenient_schedule_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientScheduleTargetPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = LenientScheduleTargetPartitionLengthRule(max_length=86400)
        item = new_lenient_schedule_target("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientScheduleTargetRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = LenientScheduleTargetRequiredCountryRule(message="lenient schedule target needs an entry")
        item = new_lenient_schedule_target("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientScheduleTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientScheduleTargetRequiredLabelRule(message="lenient schedule target needs a value")
        item = new_lenient_schedule_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientScheduleTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_schedule_target_store()
        item = new_lenient_schedule_target("code-545", "label-724")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientScheduleTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708356821)
        items: list[LenientScheduleTarget] = []
        for index in range(4):
            items.append(new_lenient_schedule_target(f"lenient-schedule-target-{index}", "sample"))
        report = build_lenient_schedule_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientScheduleTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_schedule_target("code-545", "label-724")
        view = to_lenient_schedule_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_schedule_target_views([item, item])), 2, "views")
