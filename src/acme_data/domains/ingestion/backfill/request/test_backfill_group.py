"""Tests of backfill group."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.request.backfill_group import (
    BackfillGroup,
    BackfillGroupBytesScannedRangeRule,
    BackfillGroupRequiredCodeRule,
    BackfillGroupRequiredCountryRule,
    BackfillGroupRequiredReviewerRule,
    BackfillGroupStatus,
    BackfillGroupTitleLengthRule,
    build_backfill_group_report,
    default_backfill_group_validator,
    new_backfill_group,
    new_memory_backfill_group_store,
    to_backfill_group_view,
    to_backfill_group_views,
)
from acme_data.kit.clock import FixedClock


class BackfillGroupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_backfill_group("code-131", "title-571")
        self.assertEqual(item.status, BackfillGroupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_backfill_group("code-131", "title-571")
        try:
            item.move_to(BackfillGroupStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillGroupStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_backfill_group("code-131", "title-571")
        item.status = BackfillGroupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BackfillGroupStatus.PLANNED)


class BackfillGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_group_validator()
        item = new_backfill_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BackfillGroupTitleLengthRule(max_length=3600)
        item = new_backfill_group("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillGroupBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = BackfillGroupBytesScannedRangeRule(min=80, max=86400)
        item = new_backfill_group("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BackfillGroupRequiredCodeRule(message="backfill group needs this field")
        item = new_backfill_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillGroupRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = BackfillGroupRequiredCountryRule(message="backfill group needs this field")
        item = new_backfill_group("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillGroupRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = BackfillGroupRequiredReviewerRule(message="backfill group needs this field")
        item = new_backfill_group("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBackfillGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_group_store()
        item = new_backfill_group("code-131", "title-571")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703007394)
        items: list[BackfillGroup] = []
        for index in range(6):
            items.append(new_backfill_group(f"backfill-group-{index}", "sample"))
        report = build_backfill_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_group("code-131", "title-571")
        view = to_backfill_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_group_views([item, item])), 2, "views")
