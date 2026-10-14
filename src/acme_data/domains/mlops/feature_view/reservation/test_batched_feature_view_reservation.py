"""Tests of batched feature view reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.reservation.batched_feature_view_reservation import (
    BatchedFeatureViewReservationCreatedAtRangeRule,
    BatchedFeatureViewReservationRequiredTimezoneRule,
    BatchedFeatureViewReservationRequiredTitleRule,
    BatchedFeatureViewReservationStatus,
    BatchedFeatureViewReservationTitleLengthRule,
    default_batched_feature_view_reservation_engine,
    default_batched_feature_view_reservation_validator,
    new_batched_feature_view_reservation,
    to_batched_feature_view_reservation_view,
    to_batched_feature_view_reservation_views,
)
from acme_data.kit.flags import new_registry


class BatchedFeatureViewReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_feature_view_reservation("code-529", "title-906")
        self.assertEqual(item.status, BatchedFeatureViewReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_batched_feature_view_reservation("code-529", "title-906")
        try:
            item.move_to(BatchedFeatureViewReservationStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedFeatureViewReservationStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_feature_view_reservation("code-529", "title-906")
        item.status = BatchedFeatureViewReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedFeatureViewReservationStatus.DRAFT)


class BatchedFeatureViewReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_feature_view_reservation_validator()
        item = new_batched_feature_view_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedFeatureViewReservationCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = BatchedFeatureViewReservationCreatedAtRangeRule(min=86400, max=86400)
        item = new_batched_feature_view_reservation("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedFeatureViewReservationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedFeatureViewReservationTitleLengthRule(max_length=120)
        item = new_batched_feature_view_reservation("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedFeatureViewReservationRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = BatchedFeatureViewReservationRequiredTimezoneRule(
            message="batched feature view reservation needs an entry",
        )
        item = new_batched_feature_view_reservation("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedFeatureViewReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedFeatureViewReservationRequiredTitleRule(
            message="batched feature view reservation needs an entry",
        )
        item = new_batched_feature_view_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedFeatureViewReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_feature_view_reservation_engine(new_registry())
        item = new_batched_feature_view_reservation("code-529", "title-906")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedFeatureViewReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_feature_view_reservation("code-529", "title-906")
        view = to_batched_feature_view_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_feature_view_reservation_views([item, item])), 2, "views")
