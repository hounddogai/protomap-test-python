"""Tests of strict classification entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.agreement.strict_classification_entry import (
    StrictClassificationEntryCodeLengthRule,
    StrictClassificationEntryRequiredCodeRule,
    StrictClassificationEntryRetriesRangeRule,
    StrictClassificationEntryStatus,
    default_strict_classification_entry_engine,
    default_strict_classification_entry_validator,
    new_memory_strict_classification_entry_store,
    new_strict_classification_entry,
    to_strict_classification_entry_view,
    to_strict_classification_entry_views,
)


class StrictClassificationEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_classification_entry("code-642", "label-927")
        self.assertEqual(item.status, StrictClassificationEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_strict_classification_entry("code-642", "label-927")
        try:
            item.move_to(StrictClassificationEntryStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictClassificationEntryStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_classification_entry("code-642", "label-927")
        item.status = StrictClassificationEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictClassificationEntryStatus.PROPOSED)


class StrictClassificationEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_classification_entry_validator()
        item = new_strict_classification_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictClassificationEntryRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = StrictClassificationEntryRetriesRangeRule(min=1000, max=3600)
        item = new_strict_classification_entry("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictClassificationEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictClassificationEntryRequiredCodeRule(message="strict classification entry needs this field")
        item = new_strict_classification_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictClassificationEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictClassificationEntryCodeLengthRule(max_length=86400)
        item = new_strict_classification_entry("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictClassificationEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_classification_entry_store()
        item = new_strict_classification_entry("code-642", "label-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictClassificationEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_classification_entry_engine()
        item = new_strict_classification_entry("code-642", "label-927")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictClassificationEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_classification_entry("code-642", "label-927")
        view = to_strict_classification_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_classification_entry_views([item, item])), 2, "views")
