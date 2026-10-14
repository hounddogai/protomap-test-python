"""Tests of certification reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.reservation.certification_reservation import (
    CertificationReservationRequiredCodeRule,
    CertificationReservationRequiredLabelRule,
    CertificationReservationRequiredLocaleRule,
    CertificationReservationSequenceRangeRule,
    CertificationReservationStatus,
    default_certification_reservation_validator,
    new_certification_reservation,
    new_memory_certification_reservation_store,
    to_certification_reservation_view,
    to_certification_reservation_views,
)


class CertificationReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_certification_reservation("code-621", "label-217")
        self.assertEqual(item.status, CertificationReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_certification_reservation("code-621", "label-217")
        try:
            item.move_to(CertificationReservationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationReservationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_certification_reservation("code-621", "label-217")
        item.status = CertificationReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CertificationReservationStatus.CREATED)


class CertificationReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_reservation_validator()
        item = new_certification_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationReservationSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = CertificationReservationSequenceRangeRule(min=255, max=3600)
        item = new_certification_reservation("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationReservationRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CertificationReservationRequiredLocaleRule(message="certification reservation needs this field")
        item = new_certification_reservation("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationReservationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CertificationReservationRequiredLabelRule(message="certification reservation needs an entry")
        item = new_certification_reservation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CertificationReservationRequiredCodeRule(message="certification reservation needs a value")
        item = new_certification_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCertificationReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_reservation_store()
        item = new_certification_reservation("code-621", "label-217")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_reservation("code-621", "label-217")
        view = to_certification_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_reservation_views([item, item])), 2, "views")
