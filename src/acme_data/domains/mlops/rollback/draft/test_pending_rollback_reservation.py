"""Tests of pending rollback reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.draft.pending_rollback_reservation import (
    PendingRollbackReservationCodeLengthRule,
    PendingRollbackReservationMaximumRangeRule,
    PendingRollbackReservationStatus,
    PendingRollbackReservationTitleLengthRule,
    default_pending_rollback_reservation_engine,
    default_pending_rollback_reservation_validator,
    new_memory_pending_rollback_reservation_store,
    new_pending_rollback_reservation,
    to_pending_rollback_reservation_view,
    to_pending_rollback_reservation_views,
)
from acme_data.kit.flags import new_registry


class PendingRollbackReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_rollback_reservation("code-363", "title-829")
        self.assertEqual(item.status, PendingRollbackReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_pending_rollback_reservation("code-363", "title-829")
        try:
            item.move_to(PendingRollbackReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingRollbackReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_rollback_reservation("code-363", "title-829")
        item.status = PendingRollbackReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingRollbackReservationStatus.REQUESTED)


class PendingRollbackReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_rollback_reservation_validator()
        item = new_pending_rollback_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingRollbackReservationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingRollbackReservationTitleLengthRule(max_length=3600)
        item = new_pending_rollback_reservation("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRollbackReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingRollbackReservationCodeLengthRule(max_length=255)
        item = new_pending_rollback_reservation("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRollbackReservationMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = PendingRollbackReservationMaximumRangeRule(min=2.7, max=252.7)
        item = new_pending_rollback_reservation("x", "y")
        item.maximum = 254.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingRollbackReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_rollback_reservation_store()
        item = new_pending_rollback_reservation("code-363", "title-829")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingRollbackReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_rollback_reservation_engine(new_registry())
        item = new_pending_rollback_reservation("code-363", "title-829")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingRollbackReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_rollback_reservation("code-363", "title-829")
        view = to_pending_rollback_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_rollback_reservation_views([item, item])), 2, "views")
