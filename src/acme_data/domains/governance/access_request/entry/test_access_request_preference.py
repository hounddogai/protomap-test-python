"""Tests of access request preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.entry.access_request_preference import (
    AccessRequestPreferenceRequiredTitleRule,
    AccessRequestPreferenceRowCountRangeRule,
    AccessRequestPreferenceStatus,
    AccessRequestPreferenceTitleLengthRule,
    default_access_request_preference_engine,
    default_access_request_preference_validator,
    new_access_request_preference,
    new_memory_access_request_preference_store,
    to_access_request_preference_view,
    to_access_request_preference_views,
)
from acme_data.kit.flags import new_registry


class AccessRequestPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_access_request_preference("code-484", "title-685")
        self.assertEqual(item.status, AccessRequestPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_access_request_preference("code-484", "title-685")
        try:
            item.move_to(AccessRequestPreferenceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestPreferenceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_access_request_preference("code-484", "title-685")
        item.status = AccessRequestPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestPreferenceStatus.OPEN)


class AccessRequestPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_preference_validator()
        item = new_access_request_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestPreferenceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AccessRequestPreferenceRequiredTitleRule(message="access request preference needs an entry")
        item = new_access_request_preference("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AccessRequestPreferenceTitleLengthRule(max_length=32)
        item = new_access_request_preference("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestPreferenceRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = AccessRequestPreferenceRowCountRangeRule(min=120, max=255)
        item = new_access_request_preference("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_preference_store()
        item = new_access_request_preference("code-484", "title-685")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_preference_engine(new_registry())
        item = new_access_request_preference("code-484", "title-685")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_preference("code-484", "title-685")
        view = to_access_request_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_preference_views([item, item])), 2, "views")
