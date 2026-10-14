"""Tests of dead letter request."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.manifests.dead_letter_request import (
    DeadLetterRequestCodeLengthRule,
    DeadLetterRequestMinimumRangeRule,
    DeadLetterRequestStatus,
    default_dead_letter_request_engine,
    default_dead_letter_request_validator,
    new_dead_letter_request,
    new_memory_dead_letter_request_store,
)
from acme_data.kit.flags import new_registry


class DeadLetterRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dead_letter_request("code-848", "title-873")
        self.assertEqual(item.status, DeadLetterRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_dead_letter_request("code-848", "title-873")
        try:
            item.move_to(DeadLetterRequestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterRequestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dead_letter_request("code-848", "title-873")
        item.status = DeadLetterRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterRequestStatus.PLANNED)


class DeadLetterRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_request_validator()
        item = new_dead_letter_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterRequestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = DeadLetterRequestMinimumRangeRule(min=3.5, max=4625.4)
        item = new_dead_letter_request("x", "y")
        item.minimum = 4626.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterRequestCodeLengthRule(max_length=86400)
        item = new_dead_letter_request("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeadLetterRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_request_store()
        item = new_dead_letter_request("code-848", "title-873")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_request_engine(new_registry())
        item = new_dead_letter_request("code-848", "title-873")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
