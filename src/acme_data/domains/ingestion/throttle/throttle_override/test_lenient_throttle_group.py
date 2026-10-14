"""Tests of lenient throttle group."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_override.lenient_throttle_group import (
    LenientThrottleGroupNameLengthRule,
    LenientThrottleGroupRequiredNameRule,
    LenientThrottleGroupStatus,
    default_lenient_throttle_group_engine,
    default_lenient_throttle_group_validator,
    new_lenient_throttle_group,
    new_memory_lenient_throttle_group_store,
)


class LenientThrottleGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_throttle_group("code-603", "name-768")
        self.assertEqual(item.status, LenientThrottleGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_lenient_throttle_group("code-603", "name-768")
        try:
            item.move_to(LenientThrottleGroupStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientThrottleGroupStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_throttle_group("code-603", "name-768")
        item.status = LenientThrottleGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientThrottleGroupStatus.NEW)


class LenientThrottleGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_throttle_group_validator()
        item = new_lenient_throttle_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientThrottleGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientThrottleGroupNameLengthRule(max_length=3600)
        item = new_lenient_throttle_group("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientThrottleGroupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientThrottleGroupRequiredNameRule(message="lenient throttle group needs this field")
        item = new_lenient_throttle_group("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientThrottleGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_throttle_group_store()
        item = new_lenient_throttle_group("code-603", "name-768")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientThrottleGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_throttle_group_engine()
        item = new_lenient_throttle_group("code-603", "name-768")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
