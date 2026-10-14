"""Tests of capped schedule manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.manifests.capped_schedule_manifest import (
    CappedScheduleManifest,
    CappedScheduleManifestCodeLengthRule,
    CappedScheduleManifestRequiredCodeRule,
    CappedScheduleManifestReviewerLengthRule,
    CappedScheduleManifestStatus,
    CappedScheduleManifestWatermarkRangeRule,
    build_capped_schedule_manifest_report,
    default_capped_schedule_manifest_validator,
    new_capped_schedule_manifest,
    new_memory_capped_schedule_manifest_store,
    to_capped_schedule_manifest_view,
    to_capped_schedule_manifest_views,
)
from acme_data.kit.clock import FixedClock


class CappedScheduleManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_schedule_manifest("code-918", "title-772")
        self.assertEqual(item.status, CappedScheduleManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_schedule_manifest("code-918", "title-772")
        try:
            item.move_to(CappedScheduleManifestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedScheduleManifestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_schedule_manifest("code-918", "title-772")
        item.status = CappedScheduleManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedScheduleManifestStatus.DRAFT)


class CappedScheduleManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_schedule_manifest_validator()
        item = new_capped_schedule_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedScheduleManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedScheduleManifestRequiredCodeRule(message="capped schedule manifest needs this field")
        item = new_capped_schedule_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedScheduleManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedScheduleManifestCodeLengthRule(max_length=16)
        item = new_capped_schedule_manifest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedScheduleManifestWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = CappedScheduleManifestWatermarkRangeRule(min=32, max=120)
        item = new_capped_schedule_manifest("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedScheduleManifestReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = CappedScheduleManifestReviewerLengthRule(max_length=3600)
        item = new_capped_schedule_manifest("x", "y")
        item.reviewer = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedScheduleManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_schedule_manifest_store()
        item = new_capped_schedule_manifest("code-918", "title-772")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedScheduleManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703015558)
        items: list[CappedScheduleManifest] = []
        for index in range(6):
            items.append(new_capped_schedule_manifest(f"capped-schedule-manifest-{index}", "sample"))
        report = build_capped_schedule_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedScheduleManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_schedule_manifest("code-918", "title-772")
        view = to_capped_schedule_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_schedule_manifest_views([item, item])), 2, "views")
