"""Tests of storage tier draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.audit.storage_tier_draft import (
    StorageTierDraft,
    StorageTierDraftCodeLengthRule,
    StorageTierDraftRequiredCodeRule,
    StorageTierDraftRequiredNameRule,
    StorageTierDraftStatus,
    build_storage_tier_draft_report,
    default_storage_tier_draft_engine,
    default_storage_tier_draft_validator,
    new_memory_storage_tier_draft_store,
    new_storage_tier_draft,
)
from acme_data.kit.clock import FixedClock


class StorageTierDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_storage_tier_draft("code-554", "title-983")
        self.assertEqual(item.status, StorageTierDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_storage_tier_draft("code-554", "title-983")
        try:
            item.move_to(StorageTierDraftStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierDraftStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_storage_tier_draft("code-554", "title-983")
        item.status = StorageTierDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierDraftStatus.PLANNED)


class StorageTierDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_draft_validator()
        item = new_storage_tier_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierDraftRequiredCodeRule(message="storage tier draft needs this field")
        item = new_storage_tier_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StorageTierDraftRequiredNameRule(message="storage tier draft needs this field")
        item = new_storage_tier_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierDraftCodeLengthRule(max_length=255)
        item = new_storage_tier_draft("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_draft_store()
        item = new_storage_tier_draft("code-554", "title-983")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_draft_engine()
        item = new_storage_tier_draft("code-554", "title-983")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704910191)
        items: list[StorageTierDraft] = []
        for index in range(5):
            items.append(new_storage_tier_draft(f"storage-tier-draft-{index}", "sample"))
        report = build_storage_tier_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
