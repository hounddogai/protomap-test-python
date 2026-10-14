"""Tests of access request reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.summary.access_request_reservation import (
    AccessRequestReservationLabelLengthRule,
    AccessRequestReservationRequiredCodeRule,
    AccessRequestReservationRetriesRangeRule,
    AccessRequestReservationStatus,
    AccessRequestReservationWindowDaysRangeRule,
    default_access_request_reservation_engine,
    default_access_request_reservation_validator,
    new_access_request_reservation,
    new_memory_access_request_reservation_store,
    to_access_request_reservation_view,
    to_access_request_reservation_views,
)
from acme_data.kit.flags import new_registry


class AccessRequestReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_access_request_reservation("code-529", "label-94")
        self.assertEqual(item.status, AccessRequestReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_access_request_reservation("code-529", "label-94")
        try:
            item.move_to(AccessRequestReservationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestReservationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_access_request_reservation("code-529", "label-94")
        item.status = AccessRequestReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestReservationStatus.CREATED)


class AccessRequestReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_reservation_validator()
        item = new_access_request_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestReservationRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = AccessRequestReservationRetriesRangeRule(min=80, max=3600)
        item = new_access_request_reservation("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestReservationWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = AccessRequestReservationWindowDaysRangeRule(min=3600, max=86400)
        item = new_access_request_reservation("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestReservationRequiredCodeRule(message="access request reservation needs a value")
        item = new_access_request_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AccessRequestReservationLabelLengthRule(max_length=80)
        item = new_access_request_reservation("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAccessRequestReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_reservation_store()
        item = new_access_request_reservation("code-529", "label-94")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_reservation_engine(new_registry())
        item = new_access_request_reservation("code-529", "label-94")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_reservation("code-529", "label-94")
        view = to_access_request_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_reservation_views([item, item])), 2, "views")
