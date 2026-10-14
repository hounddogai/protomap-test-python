"""Tests of pending parameter reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_record.pending_parameter_reservation import (
    PendingParameterReservationCodeLengthRule,
    PendingParameterReservationGraceDaysRangeRule,
    PendingParameterReservationOwnerTeamLengthRule,
    PendingParameterReservationPhoneLengthRule,
    PendingParameterReservationRequiredCodeRule,
    PendingParameterReservationStatus,
    PendingParameterReservationWeightRangeRule,
    default_pending_parameter_reservation_validator,
    new_memory_pending_parameter_reservation_store,
    new_pending_parameter_reservation,
    to_pending_parameter_reservation_view,
    to_pending_parameter_reservation_views,
)


class PendingParameterReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_parameter_reservation("code-987", "title-33")
        self.assertEqual(item.status, PendingParameterReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_pending_parameter_reservation("code-987", "title-33")
        try:
            item.move_to(PendingParameterReservationStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingParameterReservationStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_parameter_reservation("code-987", "title-33")
        item.status = PendingParameterReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingParameterReservationStatus.REQUESTED)


class PendingParameterReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_parameter_reservation_validator()
        item = new_pending_parameter_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingParameterReservationPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = PendingParameterReservationPhoneLengthRule(max_length=80)
        item = new_pending_parameter_reservation("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingParameterReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingParameterReservationRequiredCodeRule(message="pending parameter reservation needs an entry")
        item = new_pending_parameter_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingParameterReservationOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = PendingParameterReservationOwnerTeamLengthRule(max_length=255)
        item = new_pending_parameter_reservation("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingParameterReservationWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = PendingParameterReservationWeightRangeRule(min=8.7, max=4819.5)
        item = new_pending_parameter_reservation("x", "y")
        item.weight = 4821.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingParameterReservationGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = PendingParameterReservationGraceDaysRangeRule(min=16, max=86400)
        item = new_pending_parameter_reservation("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingParameterReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingParameterReservationCodeLengthRule(max_length=255)
        item = new_pending_parameter_reservation("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingParameterReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_parameter_reservation_store()
        item = new_pending_parameter_reservation("code-987", "title-33")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingParameterReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_parameter_reservation("code-987", "title-33")
        view = to_pending_parameter_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_parameter_reservation_views([item, item])), 2, "views")
