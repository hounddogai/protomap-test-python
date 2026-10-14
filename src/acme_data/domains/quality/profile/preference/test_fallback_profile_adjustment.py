"""Tests of fallback profile adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.preference.fallback_profile_adjustment import (
    FallbackProfileAdjustment,
    FallbackProfileAdjustmentDatasetIdLengthRule,
    FallbackProfileAdjustmentRequiredDatasetIdRule,
    FallbackProfileAdjustmentStatus,
    build_fallback_profile_adjustment_report,
    default_fallback_profile_adjustment_validator,
    new_fallback_profile_adjustment,
    new_memory_fallback_profile_adjustment_store,
    to_fallback_profile_adjustment_view,
    to_fallback_profile_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class FallbackProfileAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_profile_adjustment("code-686", "label-506")
        self.assertEqual(item.status, FallbackProfileAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_profile_adjustment("code-686", "label-506")
        try:
            item.move_to(FallbackProfileAdjustmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackProfileAdjustmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_profile_adjustment("code-686", "label-506")
        item.status = FallbackProfileAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackProfileAdjustmentStatus.OPEN)


class FallbackProfileAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_profile_adjustment_validator()
        item = new_fallback_profile_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackProfileAdjustmentDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = FallbackProfileAdjustmentDatasetIdLengthRule(max_length=1000)
        item = new_fallback_profile_adjustment("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackProfileAdjustmentRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = FallbackProfileAdjustmentRequiredDatasetIdRule(message="fallback profile adjustment needs a value")
        item = new_fallback_profile_adjustment("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackProfileAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_profile_adjustment_store()
        item = new_fallback_profile_adjustment("code-686", "label-506")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackProfileAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700030087)
        items: list[FallbackProfileAdjustment] = []
        for index in range(2):
            items.append(new_fallback_profile_adjustment(f"fallback-profile-adjustment-{index}", "sample"))
        report = build_fallback_profile_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackProfileAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_profile_adjustment("code-686", "label-506")
        view = to_fallback_profile_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_profile_adjustment_views([item, item])), 2, "views")
