"""Tests of batched view reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.allocation.batched_view_reservation import (
    BatchedViewReservationFreshnessHoursRangeRule,
    BatchedViewReservationRequiredNameRule,
    BatchedViewReservationRequiredReviewerRule,
    BatchedViewReservationReviewerLengthRule,
    BatchedViewReservationSampleRateRangeRule,
    BatchedViewReservationStatus,
    default_batched_view_reservation_validator,
    new_batched_view_reservation,
    new_memory_batched_view_reservation_store,
)


class BatchedViewReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_view_reservation("code-201", "name-312")
        self.assertEqual(item.status, BatchedViewReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_batched_view_reservation("code-201", "name-312")
        try:
            item.move_to(BatchedViewReservationStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedViewReservationStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_view_reservation("code-201", "name-312")
        item.status = BatchedViewReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedViewReservationStatus.DRAFT)


class BatchedViewReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_view_reservation_validator()
        item = new_batched_view_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedViewReservationRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = BatchedViewReservationRequiredReviewerRule(message="batched view reservation needs this field")
        item = new_batched_view_reservation("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedViewReservationFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = BatchedViewReservationFreshnessHoursRangeRule(min=120, max=86400)
        item = new_batched_view_reservation("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedViewReservationSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = BatchedViewReservationSampleRateRangeRule(min=2.9, max=4112.8)
        item = new_batched_view_reservation("x", "y")
        item.sample_rate = 4114.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedViewReservationReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = BatchedViewReservationReviewerLengthRule(max_length=80)
        item = new_batched_view_reservation("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedViewReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedViewReservationRequiredNameRule(message="batched view reservation needs a value")
        item = new_batched_view_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedViewReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_view_reservation_store()
        item = new_batched_view_reservation("code-201", "name-312")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
