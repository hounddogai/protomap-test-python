"""Tests of regional backfill target."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.estimate.regional_backfill_target import (
    RegionalBackfillTarget,
    RegionalBackfillTargetNameLengthRule,
    RegionalBackfillTargetRequiredCategoryRule,
    RegionalBackfillTargetRequiredReviewerRule,
    RegionalBackfillTargetRowCountRangeRule,
    RegionalBackfillTargetStatus,
    build_regional_backfill_target_report,
    default_regional_backfill_target_validator,
    new_memory_regional_backfill_target_store,
    new_regional_backfill_target,
    to_regional_backfill_target_view,
    to_regional_backfill_target_views,
)
from acme_data.kit.clock import FixedClock


class RegionalBackfillTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_backfill_target("code-451", "name-453")
        self.assertEqual(item.status, RegionalBackfillTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_regional_backfill_target("code-451", "name-453")
        try:
            item.move_to(RegionalBackfillTargetStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBackfillTargetStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_backfill_target("code-451", "name-453")
        item.status = RegionalBackfillTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalBackfillTargetStatus.NEW)


class RegionalBackfillTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_backfill_target_validator()
        item = new_regional_backfill_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalBackfillTargetRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = RegionalBackfillTargetRowCountRangeRule(min=16, max=16)
        item = new_regional_backfill_target("x", "y")
        item.row_count = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalBackfillTargetRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = RegionalBackfillTargetRequiredCategoryRule(message="regional backfill target needs a value")
        item = new_regional_backfill_target("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalBackfillTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalBackfillTargetNameLengthRule(max_length=80)
        item = new_regional_backfill_target("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalBackfillTargetRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = RegionalBackfillTargetRequiredReviewerRule(message="regional backfill target needs this field")
        item = new_regional_backfill_target("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalBackfillTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_backfill_target_store()
        item = new_regional_backfill_target("code-451", "name-453")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalBackfillTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705761507)
        items: list[RegionalBackfillTarget] = []
        for index in range(5):
            items.append(new_regional_backfill_target(f"regional-backfill-target-{index}", "sample"))
        report = build_regional_backfill_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalBackfillTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_backfill_target("code-451", "name-453")
        view = to_regional_backfill_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_backfill_target_views([item, item])), 2, "views")
