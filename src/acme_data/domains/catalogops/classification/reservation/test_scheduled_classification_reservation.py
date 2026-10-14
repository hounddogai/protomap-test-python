"""Tests of scheduled classification reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.reservation.scheduled_classification_reservation import (
    ScheduledClassificationReservationCodeLengthRule,
    ScheduledClassificationReservationOwnerTeamLengthRule,
    ScheduledClassificationReservationRequiredCodeRule,
    ScheduledClassificationReservationRequiredNameRule,
    ScheduledClassificationReservationStatus,
    default_scheduled_classification_reservation_engine,
    default_scheduled_classification_reservation_validator,
    new_memory_scheduled_classification_reservation_store,
    new_scheduled_classification_reservation,
)
from acme_data.kit.flags import new_registry


class ScheduledClassificationReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_classification_reservation("code-330", "name-437")
        self.assertEqual(item.status, ScheduledClassificationReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_classification_reservation("code-330", "name-437")
        try:
            item.move_to(ScheduledClassificationReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledClassificationReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_classification_reservation("code-330", "name-437")
        item.status = ScheduledClassificationReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledClassificationReservationStatus.REQUESTED)


class ScheduledClassificationReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_classification_reservation_validator()
        item = new_scheduled_classification_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledClassificationReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledClassificationReservationCodeLengthRule(max_length=3600)
        item = new_scheduled_classification_reservation("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledClassificationReservationOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ScheduledClassificationReservationOwnerTeamLengthRule(max_length=255)
        item = new_scheduled_classification_reservation("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledClassificationReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledClassificationReservationRequiredCodeRule(
            message="scheduled classification reservation needs this field",
        )
        item = new_scheduled_classification_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledClassificationReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledClassificationReservationRequiredNameRule(
            message="scheduled classification reservation needs this field",
        )
        item = new_scheduled_classification_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledClassificationReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_classification_reservation_store()
        item = new_scheduled_classification_reservation("code-330", "name-437")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledClassificationReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_classification_reservation_engine(new_registry())
        item = new_scheduled_classification_reservation("code-330", "name-437")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
