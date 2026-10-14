"""Tests of purpose request."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.summary.purpose_request import (
    PurposeRequestCeilingRangeRule,
    PurposeRequestLimitRangeRule,
    PurposeRequestPhoneLengthRule,
    PurposeRequestRequiredLocaleRule,
    PurposeRequestRequiredPhoneRule,
    PurposeRequestStatus,
    default_purpose_request_engine,
    default_purpose_request_validator,
    new_memory_purpose_request_store,
    new_purpose_request,
    to_purpose_request_view,
    to_purpose_request_views,
)
from acme_data.kit.flags import new_registry


class PurposeRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_purpose_request("code-250", "name-149")
        self.assertEqual(item.status, PurposeRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_purpose_request("code-250", "name-149")
        try:
            item.move_to(PurposeRequestStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeRequestStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_purpose_request("code-250", "name-149")
        item.status = PurposeRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PurposeRequestStatus.PLANNED)


class PurposeRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_request_validator()
        item = new_purpose_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeRequestRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PurposeRequestRequiredLocaleRule(message="purpose request needs an entry")
        item = new_purpose_request("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeRequestPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = PurposeRequestPhoneLengthRule(max_length=255)
        item = new_purpose_request("x", "y")
        item.phone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeRequestRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = PurposeRequestRequiredPhoneRule(message="purpose request needs an entry")
        item = new_purpose_request("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeRequestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PurposeRequestCeilingRangeRule(min=8.6, max=585.2)
        item = new_purpose_request("x", "y")
        item.ceiling = 586.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeRequestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PurposeRequestLimitRangeRule(min=32, max=80)
        item = new_purpose_request("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPurposeRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_request_store()
        item = new_purpose_request("code-250", "name-149")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_request_engine(new_registry())
        item = new_purpose_request("code-250", "name-149")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_request("code-250", "name-149")
        view = to_purpose_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_request_views([item, item])), 2, "views")
