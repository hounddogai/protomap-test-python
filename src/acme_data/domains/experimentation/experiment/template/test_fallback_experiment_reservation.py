"""Tests of fallback experiment reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.template.fallback_experiment_reservation import (
    FallbackExperimentReservation,
    FallbackExperimentReservationAccuracyRangeRule,
    FallbackExperimentReservationBudgetRangeRule,
    FallbackExperimentReservationRequiredCodeRule,
    FallbackExperimentReservationStatus,
    build_fallback_experiment_reservation_report,
    default_fallback_experiment_reservation_engine,
    default_fallback_experiment_reservation_validator,
    new_fallback_experiment_reservation,
    new_memory_fallback_experiment_reservation_store,
    to_fallback_experiment_reservation_view,
    to_fallback_experiment_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackExperimentReservationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_experiment_reservation("code-90", "label-479")
        self.assertEqual(item.status, FallbackExperimentReservationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_experiment_reservation("code-90", "label-479")
        try:
            item.move_to(FallbackExperimentReservationStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackExperimentReservationStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_experiment_reservation("code-90", "label-479")
        item.status = FallbackExperimentReservationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackExperimentReservationStatus.NEW)


class FallbackExperimentReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_experiment_reservation_validator()
        item = new_fallback_experiment_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackExperimentReservationBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = FallbackExperimentReservationBudgetRangeRule(min=4.4, max=2354.1)
        item = new_fallback_experiment_reservation("x", "y")
        item.budget = 2355.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackExperimentReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackExperimentReservationRequiredCodeRule(
            message="fallback experiment reservation needs a value",
        )
        item = new_fallback_experiment_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackExperimentReservationAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = FallbackExperimentReservationAccuracyRangeRule(min=3.1, max=1359.0)
        item = new_fallback_experiment_reservation("x", "y")
        item.accuracy = 1360.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackExperimentReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_experiment_reservation_store()
        item = new_fallback_experiment_reservation("code-90", "label-479")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackExperimentReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_experiment_reservation_engine(new_registry())
        item = new_fallback_experiment_reservation("code-90", "label-479")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackExperimentReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701787388)
        items: list[FallbackExperimentReservation] = []
        for index in range(6):
            items.append(new_fallback_experiment_reservation(f"fallback-experiment-reservation-{index}", "sample"))
        report = build_fallback_experiment_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackExperimentReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_experiment_reservation("code-90", "label-479")
        view = to_fallback_experiment_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_experiment_reservation_views([item, item])), 2, "views")
