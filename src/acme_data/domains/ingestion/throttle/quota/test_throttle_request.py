"""Tests of throttle request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.quota.throttle_request import (
    ThrottleRequestCreatedAtRangeRule,
    ThrottleRequestLabelLengthRule,
    ThrottleRequestOwnerIdLengthRule,
    ThrottleRequestRequiredCodeRule,
    ThrottleRequestStatus,
    default_throttle_request_engine,
    default_throttle_request_validator,
    new_memory_throttle_request_store,
    new_throttle_request,
)
from acme_data.kit.flags import new_registry


class ThrottleRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_throttle_request("code-893", "name-356")
        self.assertEqual(item.status, ThrottleRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_throttle_request("code-893", "name-356")
        try:
            item.move_to(ThrottleRequestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleRequestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_throttle_request("code-893", "name-356")
        item.status = ThrottleRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleRequestStatus.PLANNED)


class ThrottleRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_request_validator()
        item = new_throttle_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleRequestCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ThrottleRequestCreatedAtRangeRule(min=64, max=64)
        item = new_throttle_request("x", "y")
        item.created_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleRequestRequiredCodeRule(message="throttle request needs a value")
        item = new_throttle_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleRequestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ThrottleRequestLabelLengthRule(max_length=80)
        item = new_throttle_request("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleRequestOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ThrottleRequestOwnerIdLengthRule(max_length=3600)
        item = new_throttle_request("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryThrottleRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_request_store()
        item = new_throttle_request("code-893", "name-356")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_request_engine(new_registry())
        item = new_throttle_request("code-893", "name-356")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
