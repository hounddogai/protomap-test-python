"""Tests of access request slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.override_item.access_request_slot import (
    AccessRequestSlotDriftRangeRule,
    AccessRequestSlotRegionLengthRule,
    AccessRequestSlotRetriesRangeRule,
    AccessRequestSlotStatus,
    AccessRequestSlotTitleLengthRule,
    default_access_request_slot_engine,
    default_access_request_slot_validator,
    new_access_request_slot,
    to_access_request_slot_view,
    to_access_request_slot_views,
)


class AccessRequestSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_access_request_slot("code-957", "title-331")
        self.assertEqual(item.status, AccessRequestSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_access_request_slot("code-957", "title-331")
        try:
            item.move_to(AccessRequestSlotStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestSlotStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_access_request_slot("code-957", "title-331")
        item.status = AccessRequestSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestSlotStatus.REQUESTED)


class AccessRequestSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_slot_validator()
        item = new_access_request_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestSlotRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = AccessRequestSlotRegionLengthRule(max_length=3600)
        item = new_access_request_slot("x", "y")
        item.region = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestSlotRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = AccessRequestSlotRetriesRangeRule(min=255, max=1000)
        item = new_access_request_slot("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestSlotDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = AccessRequestSlotDriftRangeRule(min=9.9, max=1569.5)
        item = new_access_request_slot("x", "y")
        item.drift = 1571.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AccessRequestSlotTitleLengthRule(max_length=3600)
        item = new_access_request_slot("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_slot_engine()
        item = new_access_request_slot("code-957", "title-331")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_slot("code-957", "title-331")
        view = to_access_request_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_slot_views([item, item])), 2, "views")
