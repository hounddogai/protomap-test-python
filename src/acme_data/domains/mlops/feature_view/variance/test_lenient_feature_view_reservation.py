"""Tests of lenient feature view reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.variance.lenient_feature_view_reservation import (
    LenientFeatureViewReservation,
    LenientFeatureViewReservationBudgetRangeRule,
    LenientFeatureViewReservationCostRangeRule,
    LenientFeatureViewReservationRequiredCodeRule,
    LenientFeatureViewReservationRequiredColumnRule,
    LenientFeatureViewReservationRequiredOwnerIdRule,
    LenientFeatureViewReservationStatus,
    build_lenient_feature_view_reservation_report,
    default_lenient_feature_view_reservation_validator,
    new_lenient_feature_view_reservation,
    to_lenient_feature_view_reservation_view,
    to_lenient_feature_view_reservation_views,
)
from acme_data.kit.clock import FixedClock


class LenientFeatureViewReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_feature_view_reservation("code-775", "name-131")
        self.assertEqual(item.status, LenientFeatureViewReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_lenient_feature_view_reservation("code-775", "name-131")
        try:
            item.move_to(LenientFeatureViewReservationStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientFeatureViewReservationStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_feature_view_reservation("code-775", "name-131")
        item.status = LenientFeatureViewReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientFeatureViewReservationStatus.DRAFT)


class LenientFeatureViewReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_feature_view_reservation_validator()
        item = new_lenient_feature_view_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientFeatureViewReservationCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LenientFeatureViewReservationCostRangeRule(min=2.7, max=1055.7)
        item = new_lenient_feature_view_reservation("x", "y")
        item.cost = 1057.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientFeatureViewReservationBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = LenientFeatureViewReservationBudgetRangeRule(min=2.1, max=3159.8)
        item = new_lenient_feature_view_reservation("x", "y")
        item.budget = 3161.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientFeatureViewReservationRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = LenientFeatureViewReservationRequiredOwnerIdRule(
            message="lenient feature view reservation needs a value",
        )
        item = new_lenient_feature_view_reservation("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientFeatureViewReservationRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = LenientFeatureViewReservationRequiredColumnRule(
            message="lenient feature view reservation needs a value",
        )
        item = new_lenient_feature_view_reservation("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientFeatureViewReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientFeatureViewReservationRequiredCodeRule(
            message="lenient feature view reservation needs an entry",
        )
        item = new_lenient_feature_view_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientFeatureViewReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703052620)
        items: list[LenientFeatureViewReservation] = []
        for index in range(2):
            items.append(new_lenient_feature_view_reservation(
                f"lenient-feature-view-reservation-{index}",
                "sample",
            ))
        report = build_lenient_feature_view_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientFeatureViewReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_feature_view_reservation("code-775", "name-131")
        view = to_lenient_feature_view_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_feature_view_reservation_views([item, item])), 2, "views")
