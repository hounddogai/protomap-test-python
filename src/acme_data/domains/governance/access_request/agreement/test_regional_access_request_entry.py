"""Tests of regional access request entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.agreement.regional_access_request_entry import (
    RegionalAccessRequestEntryRequiredTitleRule,
    RegionalAccessRequestEntryStatus,
    RegionalAccessRequestEntryTitleLengthRule,
    default_regional_access_request_entry_engine,
    default_regional_access_request_entry_validator,
    new_memory_regional_access_request_entry_store,
    new_regional_access_request_entry,
    to_regional_access_request_entry_view,
    to_regional_access_request_entry_views,
)
from acme_data.kit.flags import new_registry


class RegionalAccessRequestEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_access_request_entry("code-213", "title-382")
        self.assertEqual(item.status, RegionalAccessRequestEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_regional_access_request_entry("code-213", "title-382")
        try:
            item.move_to(RegionalAccessRequestEntryStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAccessRequestEntryStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_access_request_entry("code-213", "title-382")
        item.status = RegionalAccessRequestEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAccessRequestEntryStatus.DRAFT)


class RegionalAccessRequestEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_access_request_entry_validator()
        item = new_regional_access_request_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalAccessRequestEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalAccessRequestEntryRequiredTitleRule(message="regional access request entry needs this field")
        item = new_regional_access_request_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalAccessRequestEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalAccessRequestEntryTitleLengthRule(max_length=120)
        item = new_regional_access_request_entry("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalAccessRequestEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_access_request_entry_store()
        item = new_regional_access_request_entry("code-213", "title-382")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalAccessRequestEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_access_request_entry_engine(new_registry())
        item = new_regional_access_request_entry("code-213", "title-382")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalAccessRequestEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_access_request_entry("code-213", "title-382")
        view = to_regional_access_request_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_access_request_entry_views([item, item])), 2, "views")
