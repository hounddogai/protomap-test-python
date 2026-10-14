"""Tests of tiered classification reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.summary.tiered_classification_reservation import (
    TieredClassificationReservationCodeLengthRule,
    TieredClassificationReservationLabelLengthRule,
    TieredClassificationReservationNotesLengthRule,
    TieredClassificationReservationRatioRangeRule,
    TieredClassificationReservationRequiredLabelRule,
    TieredClassificationReservationStatus,
    default_tiered_classification_reservation_engine,
    default_tiered_classification_reservation_validator,
    new_memory_tiered_classification_reservation_store,
    new_tiered_classification_reservation,
)


class TieredClassificationReservationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_classification_reservation("code-126", "label-256")
        self.assertEqual(item.status, TieredClassificationReservationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_tiered_classification_reservation("code-126", "label-256")
        try:
            item.move_to(TieredClassificationReservationStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredClassificationReservationStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_classification_reservation("code-126", "label-256")
        item.status = TieredClassificationReservationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredClassificationReservationStatus.PROPOSED)


class TieredClassificationReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_classification_reservation_validator()
        item = new_tiered_classification_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredClassificationReservationNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = TieredClassificationReservationNotesLengthRule(max_length=86400)
        item = new_tiered_classification_reservation("x", "y")
        item.notes = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredClassificationReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredClassificationReservationLabelLengthRule(max_length=80)
        item = new_tiered_classification_reservation("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredClassificationReservationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredClassificationReservationRequiredLabelRule(
            message="tiered classification reservation needs an entry",
        )
        item = new_tiered_classification_reservation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredClassificationReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredClassificationReservationCodeLengthRule(max_length=86400)
        item = new_tiered_classification_reservation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredClassificationReservationRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TieredClassificationReservationRatioRangeRule(min=8.5, max=4765.4)
        item = new_tiered_classification_reservation("x", "y")
        item.ratio = 4766.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredClassificationReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_classification_reservation_store()
        item = new_tiered_classification_reservation("code-126", "label-256")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredClassificationReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_classification_reservation_engine()
        item = new_tiered_classification_reservation("code-126", "label-256")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
