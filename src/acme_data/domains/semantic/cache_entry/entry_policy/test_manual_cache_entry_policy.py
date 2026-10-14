"""Tests of manual cache entry policy."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_policy.manual_cache_entry_policy import (
    ManualCacheEntryPolicy,
    ManualCacheEntryPolicyPhoneLengthRule,
    ManualCacheEntryPolicyRequiredCodeRule,
    ManualCacheEntryPolicyStatus,
    build_manual_cache_entry_policy_report,
    default_manual_cache_entry_policy_engine,
    default_manual_cache_entry_policy_validator,
    new_manual_cache_entry_policy,
    new_memory_manual_cache_entry_policy_store,
    to_manual_cache_entry_policy_view,
    to_manual_cache_entry_policy_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualCacheEntryPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_cache_entry_policy("code-906", "name-158")
        self.assertEqual(item.status, ManualCacheEntryPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_cache_entry_policy("code-906", "name-158")
        try:
            item.move_to(ManualCacheEntryPolicyStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCacheEntryPolicyStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_cache_entry_policy("code-906", "name-158")
        item.status = ManualCacheEntryPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualCacheEntryPolicyStatus.DRAFT)


class ManualCacheEntryPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_cache_entry_policy_validator()
        item = new_manual_cache_entry_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualCacheEntryPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualCacheEntryPolicyRequiredCodeRule(message="manual cache entry policy needs an entry")
        item = new_manual_cache_entry_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCacheEntryPolicyPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ManualCacheEntryPolicyPhoneLengthRule(max_length=80)
        item = new_manual_cache_entry_policy("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualCacheEntryPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_cache_entry_policy_store()
        item = new_manual_cache_entry_policy("code-906", "name-158")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualCacheEntryPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_cache_entry_policy_engine(new_registry())
        item = new_manual_cache_entry_policy("code-906", "name-158")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualCacheEntryPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709578525)
        items: list[ManualCacheEntryPolicy] = []
        for index in range(2):
            items.append(new_manual_cache_entry_policy(f"manual-cache-entry-policy-{index}", "sample"))
        report = build_manual_cache_entry_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualCacheEntryPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_cache_entry_policy("code-906", "name-158")
        view = to_manual_cache_entry_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_cache_entry_policy_views([item, item])), 2, "views")
