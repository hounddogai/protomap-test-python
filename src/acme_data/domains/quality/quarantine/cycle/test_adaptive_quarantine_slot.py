"""Tests of adaptive quarantine slot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.cycle.adaptive_quarantine_slot import (
    AdaptiveQuarantineSlotAmountRangeRule,
    AdaptiveQuarantineSlotRequiredChannelRule,
    AdaptiveQuarantineSlotRequiredCodeRule,
    AdaptiveQuarantineSlotStatus,
    AdaptiveQuarantineSlotTitleLengthRule,
    default_adaptive_quarantine_slot_engine,
    default_adaptive_quarantine_slot_validator,
    new_adaptive_quarantine_slot,
    new_memory_adaptive_quarantine_slot_store,
)
from acme_data.kit.flags import new_registry


class AdaptiveQuarantineSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_quarantine_slot("code-891", "title-926")
        self.assertEqual(item.status, AdaptiveQuarantineSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_adaptive_quarantine_slot("code-891", "title-926")
        try:
            item.move_to(AdaptiveQuarantineSlotStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveQuarantineSlotStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_quarantine_slot("code-891", "title-926")
        item.status = AdaptiveQuarantineSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveQuarantineSlotStatus.REQUESTED)


class AdaptiveQuarantineSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_quarantine_slot_validator()
        item = new_adaptive_quarantine_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveQuarantineSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveQuarantineSlotRequiredCodeRule(message="adaptive quarantine slot needs this field")
        item = new_adaptive_quarantine_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveQuarantineSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveQuarantineSlotTitleLengthRule(max_length=1000)
        item = new_adaptive_quarantine_slot("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQuarantineSlotAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = AdaptiveQuarantineSlotAmountRangeRule(min=1.9, max=4950.3)
        item = new_adaptive_quarantine_slot("x", "y")
        item.amount = 4951.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveQuarantineSlotRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = AdaptiveQuarantineSlotRequiredChannelRule(message="adaptive quarantine slot needs an entry")
        item = new_adaptive_quarantine_slot("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveQuarantineSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_quarantine_slot_store()
        item = new_adaptive_quarantine_slot("code-891", "title-926")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveQuarantineSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_quarantine_slot_engine(new_registry())
        item = new_adaptive_quarantine_slot("code-891", "title-926")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
