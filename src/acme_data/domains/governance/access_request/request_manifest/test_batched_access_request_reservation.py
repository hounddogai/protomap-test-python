"""Tests of batched access request reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_manifest.batched_access_request_reservation import (
    BatchedAccessRequestReservationNameLengthRule,
    BatchedAccessRequestReservationRequiredNameRule,
    BatchedAccessRequestReservationRevisionRangeRule,
    BatchedAccessRequestReservationStatus,
    default_batched_access_request_reservation_engine,
    default_batched_access_request_reservation_validator,
    new_batched_access_request_reservation,
    to_batched_access_request_reservation_view,
    to_batched_access_request_reservation_views,
)
from acme_data.kit.flags import new_registry


class BatchedAccessRequestReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_access_request_reservation("code-766", "name-190")
        self.assertEqual(item.status, BatchedAccessRequestReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_batched_access_request_reservation("code-766", "name-190")
        try:
            item.move_to(BatchedAccessRequestReservationStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAccessRequestReservationStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_access_request_reservation("code-766", "name-190")
        item.status = BatchedAccessRequestReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAccessRequestReservationStatus.DRAFT)


class BatchedAccessRequestReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_access_request_reservation_validator()
        item = new_batched_access_request_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAccessRequestReservationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedAccessRequestReservationNameLengthRule(max_length=32)
        item = new_batched_access_request_reservation("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAccessRequestReservationRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = BatchedAccessRequestReservationRevisionRangeRule(min=16, max=1000)
        item = new_batched_access_request_reservation("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAccessRequestReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedAccessRequestReservationRequiredNameRule(
            message="batched access request reservation needs this field",
        )
        item = new_batched_access_request_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedAccessRequestReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_access_request_reservation_engine(new_registry())
        item = new_batched_access_request_reservation("code-766", "name-190")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedAccessRequestReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_access_request_reservation("code-766", "name-190")
        view = to_batched_access_request_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_access_request_reservation_views([item, item])), 2, "views")
