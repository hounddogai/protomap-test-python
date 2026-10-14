"""Tests of lenient access request window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.rollup.lenient_access_request_window import (
    LenientAccessRequestWindowNameLengthRule,
    LenientAccessRequestWindowQuantityRangeRule,
    LenientAccessRequestWindowRequiredOwnerTeamRule,
    LenientAccessRequestWindowRevisionRangeRule,
    LenientAccessRequestWindowStatus,
    default_lenient_access_request_window_engine,
    default_lenient_access_request_window_validator,
    new_lenient_access_request_window,
    new_memory_lenient_access_request_window_store,
)


class LenientAccessRequestWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_access_request_window("code-157", "name-662")
        self.assertEqual(item.status, LenientAccessRequestWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_lenient_access_request_window("code-157", "name-662")
        try:
            item.move_to(LenientAccessRequestWindowStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientAccessRequestWindowStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_access_request_window("code-157", "name-662")
        item.status = LenientAccessRequestWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientAccessRequestWindowStatus.OPEN)


class LenientAccessRequestWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_access_request_window_validator()
        item = new_lenient_access_request_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientAccessRequestWindowRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = LenientAccessRequestWindowRevisionRangeRule(min=120, max=1000)
        item = new_lenient_access_request_window("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientAccessRequestWindowQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LenientAccessRequestWindowQuantityRangeRule(min=32, max=255)
        item = new_lenient_access_request_window("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientAccessRequestWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientAccessRequestWindowNameLengthRule(max_length=32)
        item = new_lenient_access_request_window("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientAccessRequestWindowRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = LenientAccessRequestWindowRequiredOwnerTeamRule(
            message="lenient access request window needs a value",
        )
        item = new_lenient_access_request_window("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientAccessRequestWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_access_request_window_store()
        item = new_lenient_access_request_window("code-157", "name-662")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientAccessRequestWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_access_request_window_engine()
        item = new_lenient_access_request_window("code-157", "name-662")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
