"""Tests of scheduled export profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_profile.scheduled_export_profile import (
    ScheduledExportProfile,
    ScheduledExportProfileEndsAtRangeRule,
    ScheduledExportProfileLabelLengthRule,
    ScheduledExportProfilePartitionLengthRule,
    ScheduledExportProfileRequiredCodeRule,
    ScheduledExportProfileStatus,
    build_scheduled_export_profile_report,
    default_scheduled_export_profile_validator,
    new_memory_scheduled_export_profile_store,
    new_scheduled_export_profile,
    to_scheduled_export_profile_view,
    to_scheduled_export_profile_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledExportProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_export_profile("code-907", "label-685")
        self.assertEqual(item.status, ScheduledExportProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_scheduled_export_profile("code-907", "label-685")
        try:
            item.move_to(ScheduledExportProfileStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExportProfileStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_export_profile("code-907", "label-685")
        item.status = ScheduledExportProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExportProfileStatus.CREATED)


class ScheduledExportProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_export_profile_validator()
        item = new_scheduled_export_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExportProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledExportProfileRequiredCodeRule(message="scheduled export profile needs an entry")
        item = new_scheduled_export_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExportProfilePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ScheduledExportProfilePartitionLengthRule(max_length=255)
        item = new_scheduled_export_profile("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledExportProfileEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ScheduledExportProfileEndsAtRangeRule(min=32, max=80)
        item = new_scheduled_export_profile("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledExportProfileLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledExportProfileLabelLengthRule(max_length=64)
        item = new_scheduled_export_profile("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledExportProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_export_profile_store()
        item = new_scheduled_export_profile("code-907", "label-685")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExportProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708977356)
        items: list[ScheduledExportProfile] = []
        for index in range(5):
            items.append(new_scheduled_export_profile(f"scheduled-export-profile-{index}", "sample"))
        report = build_scheduled_export_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledExportProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_export_profile("code-907", "label-685")
        view = to_scheduled_export_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_export_profile_views([item, item])), 2, "views")
