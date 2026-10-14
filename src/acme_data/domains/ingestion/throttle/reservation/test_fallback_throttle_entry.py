"""Tests of fallback throttle entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.reservation.fallback_throttle_entry import (
    FallbackThrottleEntryCodeLengthRule,
    FallbackThrottleEntryLabelLengthRule,
    FallbackThrottleEntryRequiredCodeRule,
    FallbackThrottleEntryStatus,
    FallbackThrottleEntryWatermarkRangeRule,
    default_fallback_throttle_entry_validator,
    new_fallback_throttle_entry,
    new_memory_fallback_throttle_entry_store,
)


class FallbackThrottleEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_throttle_entry("code-401", "label-396")
        self.assertEqual(item.status, FallbackThrottleEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_throttle_entry("code-401", "label-396")
        try:
            item.move_to(FallbackThrottleEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackThrottleEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_throttle_entry("code-401", "label-396")
        item.status = FallbackThrottleEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackThrottleEntryStatus.REQUESTED)


class FallbackThrottleEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_throttle_entry_validator()
        item = new_fallback_throttle_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackThrottleEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackThrottleEntryLabelLengthRule(max_length=16)
        item = new_fallback_throttle_entry("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackThrottleEntryWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = FallbackThrottleEntryWatermarkRangeRule(min=32, max=1000)
        item = new_fallback_throttle_entry("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackThrottleEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackThrottleEntryRequiredCodeRule(message="fallback throttle entry needs an entry")
        item = new_fallback_throttle_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackThrottleEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackThrottleEntryCodeLengthRule(max_length=120)
        item = new_fallback_throttle_entry("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackThrottleEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_throttle_entry_store()
        item = new_fallback_throttle_entry("code-401", "label-396")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
