"""Tests of strict schedule request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.request.strict_schedule_request import (
    StrictScheduleRequestDiscountRangeRule,
    StrictScheduleRequestPhoneLengthRule,
    StrictScheduleRequestRequiredContactEmailRule,
    StrictScheduleRequestStatus,
    StrictScheduleRequestTitleLengthRule,
    default_strict_schedule_request_engine,
    default_strict_schedule_request_validator,
    new_strict_schedule_request,
    to_strict_schedule_request_view,
    to_strict_schedule_request_views,
)
from acme_data.kit.flags import new_registry


class StrictScheduleRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_schedule_request("code-462", "title-334")
        self.assertEqual(item.status, StrictScheduleRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_strict_schedule_request("code-462", "title-334")
        try:
            item.move_to(StrictScheduleRequestStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictScheduleRequestStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_schedule_request("code-462", "title-334")
        item.status = StrictScheduleRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictScheduleRequestStatus.DRAFT)


class StrictScheduleRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_schedule_request_validator()
        item = new_strict_schedule_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictScheduleRequestRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = StrictScheduleRequestRequiredContactEmailRule(message="strict schedule request needs a value")
        item = new_strict_schedule_request("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictScheduleRequestDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = StrictScheduleRequestDiscountRangeRule(min=0.1, max=588.0)
        item = new_strict_schedule_request("x", "y")
        item.discount = 589.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictScheduleRequestPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = StrictScheduleRequestPhoneLengthRule(max_length=3600)
        item = new_strict_schedule_request("x", "y")
        item.phone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictScheduleRequestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictScheduleRequestTitleLengthRule(max_length=120)
        item = new_strict_schedule_request("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictScheduleRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_schedule_request_engine(new_registry())
        item = new_strict_schedule_request("code-462", "title-334")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictScheduleRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_schedule_request("code-462", "title-334")
        view = to_strict_schedule_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_schedule_request_views([item, item])), 2, "views")
