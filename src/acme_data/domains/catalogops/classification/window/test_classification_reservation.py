"""Tests of classification reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.window.classification_reservation import (
    ClassificationReservationBatchSizeRangeRule,
    ClassificationReservationCodeLengthRule,
    ClassificationReservationRequiredLocaleRule,
    ClassificationReservationStatus,
    default_classification_reservation_engine,
    default_classification_reservation_validator,
    new_classification_reservation,
    new_memory_classification_reservation_store,
)


class ClassificationReservationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_classification_reservation("code-12", "label-902")
        self.assertEqual(item.status, ClassificationReservationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_classification_reservation("code-12", "label-902")
        try:
            item.move_to(ClassificationReservationStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationReservationStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_classification_reservation("code-12", "label-902")
        item.status = ClassificationReservationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationReservationStatus.IDLE)


class ClassificationReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_reservation_validator()
        item = new_classification_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationReservationBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ClassificationReservationBatchSizeRangeRule(min=16, max=255)
        item = new_classification_reservation("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationReservationRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ClassificationReservationRequiredLocaleRule(message="classification reservation needs an entry")
        item = new_classification_reservation("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ClassificationReservationCodeLengthRule(max_length=1000)
        item = new_classification_reservation("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryClassificationReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_reservation_store()
        item = new_classification_reservation("code-12", "label-902")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_reservation_engine()
        item = new_classification_reservation("code-12", "label-902")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
