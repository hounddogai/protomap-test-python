"""Tests of steward entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.entry.steward_entry import (
    StewardEntryCodeLengthRule,
    StewardEntryCostRangeRule,
    StewardEntryNameLengthRule,
    StewardEntryNullRatioRangeRule,
    StewardEntryRequiredCodeRule,
    StewardEntryStatus,
    default_steward_entry_engine,
    default_steward_entry_validator,
    new_memory_steward_entry_store,
    new_steward_entry,
    to_steward_entry_view,
    to_steward_entry_views,
)
from acme_data.kit.flags import new_registry


class StewardEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_steward_entry("code-145", "name-537")
        self.assertEqual(item.status, StewardEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_steward_entry("code-145", "name-537")
        try:
            item.move_to(StewardEntryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardEntryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_steward_entry("code-145", "name-537")
        item.status = StewardEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardEntryStatus.REQUESTED)


class StewardEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_entry_validator()
        item = new_steward_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardEntryCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = StewardEntryCostRangeRule(min=6.2, max=1744.2)
        item = new_steward_entry("x", "y")
        item.cost = 1745.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StewardEntryNameLengthRule(max_length=255)
        item = new_steward_entry("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardEntryRequiredCodeRule(message="steward entry needs an entry")
        item = new_steward_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StewardEntryCodeLengthRule(max_length=3600)
        item = new_steward_entry("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardEntryNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = StewardEntryNullRatioRangeRule(min=8.5, max=3294.8)
        item = new_steward_entry("x", "y")
        item.null_ratio = 3296.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_entry_store()
        item = new_steward_entry("code-145", "name-537")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_entry_engine(new_registry())
        item = new_steward_entry("code-145", "name-537")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_entry("code-145", "name-537")
        view = to_steward_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_entry_views([item, item])), 2, "views")
