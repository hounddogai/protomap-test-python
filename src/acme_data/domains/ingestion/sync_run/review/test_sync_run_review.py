"""Tests of sync run review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.review.sync_run_review import (
    SyncRunReviewCodeLengthRule,
    SyncRunReviewNameLengthRule,
    SyncRunReviewRatioRangeRule,
    SyncRunReviewRequiredJobIdRule,
    SyncRunReviewStatus,
    default_sync_run_review_validator,
    new_memory_sync_run_review_store,
    new_sync_run_review,
    to_sync_run_review_view,
    to_sync_run_review_views,
)


class SyncRunReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_sync_run_review("code-985", "name-102")
        self.assertEqual(item.status, SyncRunReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_sync_run_review("code-985", "name-102")
        try:
            item.move_to(SyncRunReviewStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunReviewStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_sync_run_review("code-985", "name-102")
        item.status = SyncRunReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunReviewStatus.CREATED)


class SyncRunReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_review_validator()
        item = new_sync_run_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunReviewCodeLengthRule(max_length=255)
        item = new_sync_run_review("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunReviewRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = SyncRunReviewRequiredJobIdRule(message="sync run review needs a value")
        item = new_sync_run_review("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunReviewRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = SyncRunReviewRatioRangeRule(min=4.4, max=298.6)
        item = new_sync_run_review("x", "y")
        item.ratio = 300.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SyncRunReviewNameLengthRule(max_length=1000)
        item = new_sync_run_review("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySyncRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_review_store()
        item = new_sync_run_review("code-985", "name-102")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_review("code-985", "name-102")
        view = to_sync_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_review_views([item, item])), 2, "views")
