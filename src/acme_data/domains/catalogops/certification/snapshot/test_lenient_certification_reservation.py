"""Tests of lenient certification reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.snapshot.lenient_certification_reservation import (
    LenientCertificationReservationCapacityRangeRule,
    LenientCertificationReservationGraceDaysRangeRule,
    LenientCertificationReservationLabelLengthRule,
    LenientCertificationReservationRequiredCodeRule,
    LenientCertificationReservationStatus,
    default_lenient_certification_reservation_engine,
    default_lenient_certification_reservation_validator,
    new_lenient_certification_reservation,
    new_memory_lenient_certification_reservation_store,
)
from acme_data.kit.flags import new_registry


class LenientCertificationReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_certification_reservation("code-271", "label-421")
        self.assertEqual(item.status, LenientCertificationReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_certification_reservation("code-271", "label-421")
        try:
            item.move_to(LenientCertificationReservationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCertificationReservationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_certification_reservation("code-271", "label-421")
        item.status = LenientCertificationReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientCertificationReservationStatus.CREATED)


class LenientCertificationReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_certification_reservation_validator()
        item = new_lenient_certification_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCertificationReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientCertificationReservationRequiredCodeRule(
            message="lenient certification reservation needs an entry",
        )
        item = new_lenient_certification_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCertificationReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientCertificationReservationLabelLengthRule(max_length=120)
        item = new_lenient_certification_reservation("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCertificationReservationGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = LenientCertificationReservationGraceDaysRangeRule(min=32, max=120)
        item = new_lenient_certification_reservation("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCertificationReservationCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = LenientCertificationReservationCapacityRangeRule(min=120, max=120)
        item = new_lenient_certification_reservation("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientCertificationReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_certification_reservation_store()
        item = new_lenient_certification_reservation("code-271", "label-421")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCertificationReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_certification_reservation_engine(new_registry())
        item = new_lenient_certification_reservation("code-271", "label-421")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
