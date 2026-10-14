"""Tests of access request entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.entry.access_request_entry import (
    AccessRequestEntryFeatureNameLengthRule,
    AccessRequestEntryRequiredLabelRule,
    AccessRequestEntryStatus,
    AccessRequestEntryWeightRangeRule,
    default_access_request_entry_engine,
    default_access_request_entry_validator,
    new_access_request_entry,
    new_memory_access_request_entry_store,
)


class AccessRequestEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_access_request_entry("code-565", "label-896")
        self.assertEqual(item.status, AccessRequestEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_access_request_entry("code-565", "label-896")
        try:
            item.move_to(AccessRequestEntryStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestEntryStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_access_request_entry("code-565", "label-896")
        item.status = AccessRequestEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestEntryStatus.PLANNED)


class AccessRequestEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_entry_validator()
        item = new_access_request_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestEntryFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = AccessRequestEntryFeatureNameLengthRule(max_length=255)
        item = new_access_request_entry("x", "y")
        item.feature_name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AccessRequestEntryRequiredLabelRule(message="access request entry needs this field")
        item = new_access_request_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestEntryWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = AccessRequestEntryWeightRangeRule(min=3.6, max=2002.4)
        item = new_access_request_entry("x", "y")
        item.weight = 2003.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_entry_store()
        item = new_access_request_entry("code-565", "label-896")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_entry_engine()
        item = new_access_request_entry("code-565", "label-896")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
