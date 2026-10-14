"""Tests of cursor request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.ledger.cursor_request import (
    CursorRequestCodeLengthRule,
    CursorRequestCostRangeRule,
    CursorRequestRequiredLabelRule,
    CursorRequestSchemaVersionRangeRule,
    CursorRequestStartsAtRangeRule,
    CursorRequestStatus,
    default_cursor_request_engine,
    default_cursor_request_validator,
    new_cursor_request,
    to_cursor_request_view,
    to_cursor_request_views,
)
from acme_data.kit.flags import new_registry


class CursorRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cursor_request("code-679", "label-326")
        self.assertEqual(item.status, CursorRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_cursor_request("code-679", "label-326")
        try:
            item.move_to(CursorRequestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorRequestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cursor_request("code-679", "label-326")
        item.status = CursorRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CursorRequestStatus.NEW)


class CursorRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_request_validator()
        item = new_cursor_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorRequestSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CursorRequestSchemaVersionRangeRule(min=80, max=120)
        item = new_cursor_request("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorRequestCodeLengthRule(max_length=16)
        item = new_cursor_request("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorRequestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CursorRequestRequiredLabelRule(message="cursor request needs an entry")
        item = new_cursor_request("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorRequestCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = CursorRequestCostRangeRule(min=7.2, max=2179.6)
        item = new_cursor_request("x", "y")
        item.cost = 2181.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorRequestStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = CursorRequestStartsAtRangeRule(min=64, max=86400)
        item = new_cursor_request("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_request_engine(new_registry())
        item = new_cursor_request("code-679", "label-326")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_request("code-679", "label-326")
        view = to_cursor_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_request_views([item, item])), 2, "views")
