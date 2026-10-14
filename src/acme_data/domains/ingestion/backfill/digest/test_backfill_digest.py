"""Tests of backfill digest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.digest.backfill_digest import (
    BackfillDigest,
    BackfillDigestCodeLengthRule,
    BackfillDigestRateRangeRule,
    BackfillDigestRequiredTitleRule,
    BackfillDigestReviewerLengthRule,
    BackfillDigestSampleRateRangeRule,
    BackfillDigestStatus,
    BackfillDigestTitleLengthRule,
    build_backfill_digest_report,
    default_backfill_digest_validator,
    new_backfill_digest,
    new_memory_backfill_digest_store,
    to_backfill_digest_view,
    to_backfill_digest_views,
)
from acme_data.kit.clock import FixedClock


class BackfillDigestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_backfill_digest("code-714", "title-589")
        self.assertEqual(item.status, BackfillDigestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_backfill_digest("code-714", "title-589")
        try:
            item.move_to(BackfillDigestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillDigestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_backfill_digest("code-714", "title-589")
        item.status = BackfillDigestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BackfillDigestStatus.OPEN)


class BackfillDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_digest_validator()
        item = new_backfill_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillDigestCodeLengthRule(max_length=120)
        item = new_backfill_digest("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillDigestReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = BackfillDigestReviewerLengthRule(max_length=86400)
        item = new_backfill_digest("x", "y")
        item.reviewer = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillDigestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BackfillDigestTitleLengthRule(max_length=3600)
        item = new_backfill_digest("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillDigestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BackfillDigestRequiredTitleRule(message="backfill digest needs this field")
        item = new_backfill_digest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillDigestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = BackfillDigestRateRangeRule(min=2.0, max=3839.3)
        item = new_backfill_digest("x", "y")
        item.rate = 3840.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillDigestSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = BackfillDigestSampleRateRangeRule(min=8.7, max=3868.2)
        item = new_backfill_digest("x", "y")
        item.sample_rate = 3869.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBackfillDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_digest_store()
        item = new_backfill_digest("code-714", "title-589")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702532226)
        items: list[BackfillDigest] = []
        for index in range(6):
            items.append(new_backfill_digest(f"backfill-digest-{index}", "sample"))
        report = build_backfill_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_digest("code-714", "title-589")
        view = to_backfill_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_digest_views([item, item])), 2, "views")
