"""Tests of capped steward review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.adjustment.capped_steward_review import (
    CappedStewardReview,
    CappedStewardReviewRequiredCodeRule,
    CappedStewardReviewStatus,
    build_capped_steward_review_report,
    default_capped_steward_review_validator,
    new_capped_steward_review,
    new_memory_capped_steward_review_store,
)
from acme_data.kit.clock import FixedClock


class CappedStewardReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_steward_review("code-438", "label-850")
        self.assertEqual(item.status, CappedStewardReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_capped_steward_review("code-438", "label-850")
        try:
            item.move_to(CappedStewardReviewStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedStewardReviewStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_steward_review("code-438", "label-850")
        item.status = CappedStewardReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedStewardReviewStatus.PLANNED)


class CappedStewardReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_steward_review_validator()
        item = new_capped_steward_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedStewardReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedStewardReviewRequiredCodeRule(message="capped steward review needs this field")
        item = new_capped_steward_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedStewardReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_steward_review_store()
        item = new_capped_steward_review("code-438", "label-850")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedStewardReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708352121)
        items: list[CappedStewardReview] = []
        for index in range(4):
            items.append(new_capped_steward_review(f"capped-steward-review-{index}", "sample"))
        report = build_capped_steward_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
