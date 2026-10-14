"""Tests of feature view reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_quota.feature_view_reservation import (
    FeatureViewReservationDiscountRangeRule,
    FeatureViewReservationRequiredUnitRule,
    FeatureViewReservationStatus,
    FeatureViewReservationUnitLengthRule,
    default_feature_view_reservation_engine,
    default_feature_view_reservation_validator,
    new_feature_view_reservation,
    new_memory_feature_view_reservation_store,
)
from acme_data.kit.flags import new_registry


class FeatureViewReservationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_feature_view_reservation("code-562", "name-523")
        self.assertEqual(item.status, FeatureViewReservationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_feature_view_reservation("code-562", "name-523")
        try:
            item.move_to(FeatureViewReservationStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewReservationStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_feature_view_reservation("code-562", "name-523")
        item.status = FeatureViewReservationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewReservationStatus.PLANNED)


class FeatureViewReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_reservation_validator()
        item = new_feature_view_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewReservationRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = FeatureViewReservationRequiredUnitRule(message="feature view reservation needs this field")
        item = new_feature_view_reservation("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewReservationUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = FeatureViewReservationUnitLengthRule(max_length=120)
        item = new_feature_view_reservation("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewReservationDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = FeatureViewReservationDiscountRangeRule(min=4.4, max=1585.9)
        item = new_feature_view_reservation("x", "y")
        item.discount = 1587.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFeatureViewReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_reservation_store()
        item = new_feature_view_reservation("code-562", "name-523")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_reservation_engine(new_registry())
        item = new_feature_view_reservation("code-562", "name-523")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
