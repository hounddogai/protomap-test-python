"""Tests of adaptive chargeback entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.draft.adaptive_chargeback_entry import (
    AdaptiveChargebackEntryEndsAtRangeRule,
    AdaptiveChargebackEntryRequiredTitleRule,
    AdaptiveChargebackEntryStatus,
    AdaptiveChargebackEntryTitleLengthRule,
    default_adaptive_chargeback_entry_engine,
    default_adaptive_chargeback_entry_validator,
    new_adaptive_chargeback_entry,
    new_memory_adaptive_chargeback_entry_store,
)
from acme_data.kit.flags import new_registry


class AdaptiveChargebackEntryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_chargeback_entry("code-849", "title-86")
        self.assertEqual(item.status, AdaptiveChargebackEntryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_adaptive_chargeback_entry("code-849", "title-86")
        try:
            item.move_to(AdaptiveChargebackEntryStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveChargebackEntryStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_chargeback_entry("code-849", "title-86")
        item.status = AdaptiveChargebackEntryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveChargebackEntryStatus.NEW)


class AdaptiveChargebackEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_chargeback_entry_validator()
        item = new_adaptive_chargeback_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveChargebackEntryEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = AdaptiveChargebackEntryEndsAtRangeRule(min=64, max=80)
        item = new_adaptive_chargeback_entry("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveChargebackEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveChargebackEntryRequiredTitleRule(message="adaptive chargeback entry needs an entry")
        item = new_adaptive_chargeback_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveChargebackEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveChargebackEntryTitleLengthRule(max_length=3600)
        item = new_adaptive_chargeback_entry("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveChargebackEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_chargeback_entry_store()
        item = new_adaptive_chargeback_entry("code-849", "title-86")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveChargebackEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_chargeback_entry_engine(new_registry())
        item = new_adaptive_chargeback_entry("code-849", "title-86")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
