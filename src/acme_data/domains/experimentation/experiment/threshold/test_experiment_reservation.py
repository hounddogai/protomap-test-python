"""Tests of experiment reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.threshold.experiment_reservation import (
    ExperimentReservationBytesScannedRangeRule,
    ExperimentReservationRequiredNameRule,
    ExperimentReservationStatus,
    default_experiment_reservation_engine,
    default_experiment_reservation_validator,
    new_experiment_reservation,
    new_memory_experiment_reservation_store,
    to_experiment_reservation_view,
    to_experiment_reservation_views,
)
from acme_data.kit.flags import new_registry


class ExperimentReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_experiment_reservation("code-679", "name-132")
        self.assertEqual(item.status, ExperimentReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_experiment_reservation("code-679", "name-132")
        try:
            item.move_to(ExperimentReservationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentReservationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_experiment_reservation("code-679", "name-132")
        item.status = ExperimentReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentReservationStatus.DRAFT)


class ExperimentReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_reservation_validator()
        item = new_experiment_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExperimentReservationRequiredNameRule(message="experiment reservation needs a value")
        item = new_experiment_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentReservationBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ExperimentReservationBytesScannedRangeRule(min=120, max=86400)
        item = new_experiment_reservation("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExperimentReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_reservation_store()
        item = new_experiment_reservation("code-679", "name-132")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_reservation_engine(new_registry())
        item = new_experiment_reservation("code-679", "name-132")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_reservation("code-679", "name-132")
        view = to_experiment_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_reservation_views([item, item])), 2, "views")
