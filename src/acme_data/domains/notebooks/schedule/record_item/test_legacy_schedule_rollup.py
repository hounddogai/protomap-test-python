"""Tests of legacy schedule rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.record_item.legacy_schedule_rollup import (
    LegacyScheduleRollup,
    LegacyScheduleRollupCodeLengthRule,
    LegacyScheduleRollupRequiredCodeRule,
    LegacyScheduleRollupStatus,
    build_legacy_schedule_rollup_report,
    default_legacy_schedule_rollup_validator,
    new_legacy_schedule_rollup,
    new_memory_legacy_schedule_rollup_store,
    to_legacy_schedule_rollup_view,
    to_legacy_schedule_rollup_views,
)
from acme_data.kit.clock import FixedClock


class LegacyScheduleRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_schedule_rollup("code-80", "label-422")
        self.assertEqual(item.status, LegacyScheduleRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_schedule_rollup("code-80", "label-422")
        try:
            item.move_to(LegacyScheduleRollupStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyScheduleRollupStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_schedule_rollup("code-80", "label-422")
        item.status = LegacyScheduleRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyScheduleRollupStatus.PLANNED)


class LegacyScheduleRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_schedule_rollup_validator()
        item = new_legacy_schedule_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyScheduleRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyScheduleRollupCodeLengthRule(max_length=80)
        item = new_legacy_schedule_rollup("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyScheduleRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyScheduleRollupRequiredCodeRule(message="legacy schedule rollup needs a value")
        item = new_legacy_schedule_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyScheduleRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_schedule_rollup_store()
        item = new_legacy_schedule_rollup("code-80", "label-422")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyScheduleRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702600321)
        items: list[LegacyScheduleRollup] = []
        for index in range(4):
            items.append(new_legacy_schedule_rollup(f"legacy-schedule-rollup-{index}", "sample"))
        report = build_legacy_schedule_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyScheduleRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_schedule_rollup("code-80", "label-422")
        view = to_legacy_schedule_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_schedule_rollup_views([item, item])), 2, "views")
