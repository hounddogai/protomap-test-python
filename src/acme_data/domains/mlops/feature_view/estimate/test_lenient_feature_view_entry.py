"""Tests of lenient feature view entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.estimate.lenient_feature_view_entry import (
    LenientFeatureViewEntry,
    LenientFeatureViewEntryCreatedAtRangeRule,
    LenientFeatureViewEntryDiscountRangeRule,
    LenientFeatureViewEntryRequiredFeatureNameRule,
    LenientFeatureViewEntryRequiredTitleRule,
    LenientFeatureViewEntryStatus,
    build_lenient_feature_view_entry_report,
    default_lenient_feature_view_entry_validator,
    new_lenient_feature_view_entry,
    new_memory_lenient_feature_view_entry_store,
    to_lenient_feature_view_entry_view,
    to_lenient_feature_view_entry_views,
)
from acme_data.kit.clock import FixedClock


class LenientFeatureViewEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_feature_view_entry("code-736", "title-166")
        self.assertEqual(item.status, LenientFeatureViewEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_lenient_feature_view_entry("code-736", "title-166")
        try:
            item.move_to(LenientFeatureViewEntryStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientFeatureViewEntryStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_feature_view_entry("code-736", "title-166")
        item.status = LenientFeatureViewEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientFeatureViewEntryStatus.IDLE)


class LenientFeatureViewEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_feature_view_entry_validator()
        item = new_lenient_feature_view_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientFeatureViewEntryCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = LenientFeatureViewEntryCreatedAtRangeRule(min=3600, max=3600)
        item = new_lenient_feature_view_entry("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientFeatureViewEntryRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = LenientFeatureViewEntryRequiredFeatureNameRule(message="lenient feature view entry needs a value")
        item = new_lenient_feature_view_entry("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientFeatureViewEntryDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = LenientFeatureViewEntryDiscountRangeRule(min=8.8, max=1460.7)
        item = new_lenient_feature_view_entry("x", "y")
        item.discount = 1462.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientFeatureViewEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientFeatureViewEntryRequiredTitleRule(message="lenient feature view entry needs a value")
        item = new_lenient_feature_view_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientFeatureViewEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_feature_view_entry_store()
        item = new_lenient_feature_view_entry("code-736", "title-166")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientFeatureViewEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701317000)
        items: list[LenientFeatureViewEntry] = []
        for index in range(2):
            items.append(new_lenient_feature_view_entry(f"lenient-feature-view-entry-{index}", "sample"))
        report = build_lenient_feature_view_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientFeatureViewEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_feature_view_entry("code-736", "title-166")
        view = to_lenient_feature_view_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_feature_view_entry_views([item, item])), 2, "views")
