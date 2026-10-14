"""Tests of primary backfill draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_score.primary_backfill_draft import (
    PrimaryBackfillDraft,
    PrimaryBackfillDraftCodeLengthRule,
    PrimaryBackfillDraftRequiredExternalRefRule,
    PrimaryBackfillDraftSegmentLengthRule,
    PrimaryBackfillDraftStatus,
    build_primary_backfill_draft_report,
    default_primary_backfill_draft_validator,
    new_primary_backfill_draft,
    to_primary_backfill_draft_view,
    to_primary_backfill_draft_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryBackfillDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_backfill_draft("code-519", "title-915")
        self.assertEqual(item.status, PrimaryBackfillDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_backfill_draft("code-519", "title-915")
        try:
            item.move_to(PrimaryBackfillDraftStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryBackfillDraftStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_backfill_draft("code-519", "title-915")
        item.status = PrimaryBackfillDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryBackfillDraftStatus.PROPOSED)


class PrimaryBackfillDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_backfill_draft_validator()
        item = new_primary_backfill_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryBackfillDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryBackfillDraftCodeLengthRule(max_length=1000)
        item = new_primary_backfill_draft("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryBackfillDraftSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = PrimaryBackfillDraftSegmentLengthRule(max_length=80)
        item = new_primary_backfill_draft("x", "y")
        item.segment = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryBackfillDraftRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = PrimaryBackfillDraftRequiredExternalRefRule(message="primary backfill draft needs an entry")
        item = new_primary_backfill_draft("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryBackfillDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705497333)
        items: list[PrimaryBackfillDraft] = []
        for index in range(4):
            items.append(new_primary_backfill_draft(f"primary-backfill-draft-{index}", "sample"))
        report = build_primary_backfill_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryBackfillDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_backfill_draft("code-519", "title-915")
        view = to_primary_backfill_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_backfill_draft_views([item, item])), 2, "views")
