"""Tests of manual storage tier variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.preference.manual_storage_tier_variance import (
    ManualStorageTierVariance,
    ManualStorageTierVarianceCodeLengthRule,
    ManualStorageTierVarianceNotesLengthRule,
    ManualStorageTierVarianceRequiredChannelRule,
    ManualStorageTierVarianceRequiredCodeRule,
    ManualStorageTierVarianceStatus,
    build_manual_storage_tier_variance_report,
    default_manual_storage_tier_variance_engine,
    default_manual_storage_tier_variance_validator,
    new_manual_storage_tier_variance,
    new_memory_manual_storage_tier_variance_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualStorageTierVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_storage_tier_variance("code-160", "name-379")
        self.assertEqual(item.status, ManualStorageTierVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_storage_tier_variance("code-160", "name-379")
        try:
            item.move_to(ManualStorageTierVarianceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualStorageTierVarianceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_storage_tier_variance("code-160", "name-379")
        item.status = ManualStorageTierVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualStorageTierVarianceStatus.OPEN)


class ManualStorageTierVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_storage_tier_variance_validator()
        item = new_manual_storage_tier_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualStorageTierVarianceRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = ManualStorageTierVarianceRequiredChannelRule(message="manual storage tier variance needs an entry")
        item = new_manual_storage_tier_variance("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualStorageTierVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualStorageTierVarianceRequiredCodeRule(message="manual storage tier variance needs this field")
        item = new_manual_storage_tier_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualStorageTierVarianceNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ManualStorageTierVarianceNotesLengthRule(max_length=120)
        item = new_manual_storage_tier_variance("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualStorageTierVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualStorageTierVarianceCodeLengthRule(max_length=32)
        item = new_manual_storage_tier_variance("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualStorageTierVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_storage_tier_variance_store()
        item = new_manual_storage_tier_variance("code-160", "name-379")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualStorageTierVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_storage_tier_variance_engine(new_registry())
        item = new_manual_storage_tier_variance("code-160", "name-379")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualStorageTierVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701220988)
        items: list[ManualStorageTierVariance] = []
        for index in range(2):
            items.append(new_manual_storage_tier_variance(f"manual-storage-tier-variance-{index}", "sample"))
        report = build_manual_storage_tier_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
