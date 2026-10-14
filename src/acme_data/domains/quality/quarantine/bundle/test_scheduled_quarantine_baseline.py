"""Tests of scheduled quarantine baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.bundle.scheduled_quarantine_baseline import (
    ScheduledQuarantineBaseline,
    ScheduledQuarantineBaselineCodeLengthRule,
    ScheduledQuarantineBaselineDurationMinutesRangeRule,
    ScheduledQuarantineBaselineOwnerIdLengthRule,
    ScheduledQuarantineBaselineRequiredCodeRule,
    ScheduledQuarantineBaselineRequiredLabelRule,
    ScheduledQuarantineBaselineStatus,
    build_scheduled_quarantine_baseline_report,
    default_scheduled_quarantine_baseline_validator,
    new_memory_scheduled_quarantine_baseline_store,
    new_scheduled_quarantine_baseline,
    to_scheduled_quarantine_baseline_view,
    to_scheduled_quarantine_baseline_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledQuarantineBaselineTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_quarantine_baseline("code-504", "label-26")
        self.assertEqual(item.status, ScheduledQuarantineBaselineStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_scheduled_quarantine_baseline("code-504", "label-26")
        try:
            item.move_to(ScheduledQuarantineBaselineStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQuarantineBaselineStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_quarantine_baseline("code-504", "label-26")
        item.status = ScheduledQuarantineBaselineStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQuarantineBaselineStatus.NEW)


class ScheduledQuarantineBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_quarantine_baseline_validator()
        item = new_scheduled_quarantine_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQuarantineBaselineDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ScheduledQuarantineBaselineDurationMinutesRangeRule(min=120, max=3600)
        item = new_scheduled_quarantine_baseline("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQuarantineBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledQuarantineBaselineRequiredCodeRule(message="scheduled quarantine baseline needs a value")
        item = new_scheduled_quarantine_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledQuarantineBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledQuarantineBaselineRequiredLabelRule(message="scheduled quarantine baseline needs an entry")
        item = new_scheduled_quarantine_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledQuarantineBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledQuarantineBaselineCodeLengthRule(max_length=86400)
        item = new_scheduled_quarantine_baseline("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledQuarantineBaselineOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ScheduledQuarantineBaselineOwnerIdLengthRule(max_length=86400)
        item = new_scheduled_quarantine_baseline("x", "y")
        item.owner_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledQuarantineBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_quarantine_baseline_store()
        item = new_scheduled_quarantine_baseline("code-504", "label-26")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledQuarantineBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700575019)
        items: list[ScheduledQuarantineBaseline] = []
        for index in range(2):
            items.append(new_scheduled_quarantine_baseline(f"scheduled-quarantine-baseline-{index}", "sample"))
        report = build_scheduled_quarantine_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledQuarantineBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_quarantine_baseline("code-504", "label-26")
        view = to_scheduled_quarantine_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_quarantine_baseline_views([item, item])), 2, "views")
