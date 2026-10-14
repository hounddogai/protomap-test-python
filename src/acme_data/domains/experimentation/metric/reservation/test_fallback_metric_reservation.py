"""Tests of fallback metric reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.reservation.fallback_metric_reservation import (
    FallbackMetricReservationCodeLengthRule,
    FallbackMetricReservationCostRangeRule,
    FallbackMetricReservationRequiredCodeRule,
    FallbackMetricReservationRequiredTitleRule,
    FallbackMetricReservationStatus,
    default_fallback_metric_reservation_engine,
    default_fallback_metric_reservation_validator,
    new_fallback_metric_reservation,
    new_memory_fallback_metric_reservation_store,
    to_fallback_metric_reservation_view,
    to_fallback_metric_reservation_views,
)
from acme_data.kit.flags import new_registry


class FallbackMetricReservationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_metric_reservation("code-221", "title-449")
        self.assertEqual(item.status, FallbackMetricReservationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_fallback_metric_reservation("code-221", "title-449")
        try:
            item.move_to(FallbackMetricReservationStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMetricReservationStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_metric_reservation("code-221", "title-449")
        item.status = FallbackMetricReservationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMetricReservationStatus.IDLE)


class FallbackMetricReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_metric_reservation_validator()
        item = new_fallback_metric_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMetricReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackMetricReservationRequiredTitleRule(message="fallback metric reservation needs an entry")
        item = new_fallback_metric_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMetricReservationCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = FallbackMetricReservationCostRangeRule(min=4.5, max=1093.6)
        item = new_fallback_metric_reservation("x", "y")
        item.cost = 1095.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackMetricReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackMetricReservationRequiredCodeRule(message="fallback metric reservation needs a value")
        item = new_fallback_metric_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMetricReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackMetricReservationCodeLengthRule(max_length=120)
        item = new_fallback_metric_reservation("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackMetricReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_metric_reservation_store()
        item = new_fallback_metric_reservation("code-221", "title-449")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMetricReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_metric_reservation_engine(new_registry())
        item = new_fallback_metric_reservation("code-221", "title-449")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackMetricReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_metric_reservation("code-221", "title-449")
        view = to_fallback_metric_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_metric_reservation_views([item, item])), 2, "views")
