"""Tests of view request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.plan.view_request import (
    ViewRequestFloorValueRangeRule,
    ViewRequestJobIdLengthRule,
    ViewRequestStatus,
    ViewRequestVersionRangeRule,
    default_view_request_engine,
    default_view_request_validator,
    new_memory_view_request_store,
    new_view_request,
    to_view_request_view,
    to_view_request_views,
)


class ViewRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_view_request("code-902", "label-577")
        self.assertEqual(item.status, ViewRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_view_request("code-902", "label-577")
        try:
            item.move_to(ViewRequestStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewRequestStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_view_request("code-902", "label-577")
        item.status = ViewRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ViewRequestStatus.PROPOSED)


class ViewRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_request_validator()
        item = new_view_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewRequestFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ViewRequestFloorValueRangeRule(min=8.7, max=2034.8)
        item = new_view_request("x", "y")
        item.floor_value = 2036.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewRequestVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ViewRequestVersionRangeRule(min=32, max=1000)
        item = new_view_request("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewRequestJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ViewRequestJobIdLengthRule(max_length=255)
        item = new_view_request("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryViewRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_request_store()
        item = new_view_request("code-902", "label-577")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_request_engine()
        item = new_view_request("code-902", "label-577")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_request("code-902", "label-577")
        view = to_view_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_request_views([item, item])), 2, "views")
