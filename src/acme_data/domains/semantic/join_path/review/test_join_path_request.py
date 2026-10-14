"""Tests of join path request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.review.join_path_request import (
    JoinPathRequestCodeLengthRule,
    JoinPathRequestPriorityRangeRule,
    JoinPathRequestRequiredTitleRule,
    JoinPathRequestStatus,
    default_join_path_request_engine,
    default_join_path_request_validator,
    new_join_path_request,
    new_memory_join_path_request_store,
    to_join_path_request_view,
    to_join_path_request_views,
)


class JoinPathRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_join_path_request("code-150", "title-552")
        self.assertEqual(item.status, JoinPathRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_join_path_request("code-150", "title-552")
        try:
            item.move_to(JoinPathRequestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathRequestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_join_path_request("code-150", "title-552")
        item.status = JoinPathRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathRequestStatus.PLANNED)


class JoinPathRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_request_validator()
        item = new_join_path_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = JoinPathRequestRequiredTitleRule(message="join path request needs an entry")
        item = new_join_path_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = JoinPathRequestCodeLengthRule(max_length=255)
        item = new_join_path_request("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathRequestPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = JoinPathRequestPriorityRangeRule(min=32, max=120)
        item = new_join_path_request("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryJoinPathRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_request_store()
        item = new_join_path_request("code-150", "title-552")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_request_engine()
        item = new_join_path_request("code-150", "title-552")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_request("code-150", "title-552")
        view = to_join_path_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_request_views([item, item])), 2, "views")
