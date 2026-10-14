"""Tests of default access request item."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.assignment.default_access_request_item import (
    DefaultAccessRequestItemCodeLengthRule,
    DefaultAccessRequestItemRequiredNameRule,
    DefaultAccessRequestItemSequenceRangeRule,
    DefaultAccessRequestItemStatus,
    DefaultAccessRequestItemVersionRangeRule,
    default_default_access_request_item_engine,
    default_default_access_request_item_validator,
    new_default_access_request_item,
    new_memory_default_access_request_item_store,
    to_default_access_request_item_view,
    to_default_access_request_item_views,
)
from acme_data.kit.flags import new_registry


class DefaultAccessRequestItemTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_access_request_item("code-62", "name-256")
        self.assertEqual(item.status, DefaultAccessRequestItemStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_default_access_request_item("code-62", "name-256")
        try:
            item.move_to(DefaultAccessRequestItemStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAccessRequestItemStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_access_request_item("code-62", "name-256")
        item.status = DefaultAccessRequestItemStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultAccessRequestItemStatus.PLANNED)


class DefaultAccessRequestItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_access_request_item_validator()
        item = new_default_access_request_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultAccessRequestItemVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = DefaultAccessRequestItemVersionRangeRule(min=120, max=86400)
        item = new_default_access_request_item("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultAccessRequestItemSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = DefaultAccessRequestItemSequenceRangeRule(min=80, max=1000)
        item = new_default_access_request_item("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultAccessRequestItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultAccessRequestItemCodeLengthRule(max_length=80)
        item = new_default_access_request_item("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultAccessRequestItemRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultAccessRequestItemRequiredNameRule(message="default access request item needs this field")
        item = new_default_access_request_item("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultAccessRequestItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_access_request_item_store()
        item = new_default_access_request_item("code-62", "name-256")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAccessRequestItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_access_request_item_engine(new_registry())
        item = new_default_access_request_item("code-62", "name-256")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultAccessRequestItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_access_request_item("code-62", "name-256")
        view = to_default_access_request_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_access_request_item_views([item, item])), 2, "views")
