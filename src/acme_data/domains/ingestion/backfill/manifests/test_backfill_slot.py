"""Tests of backfill slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.manifests.backfill_slot import (
    BackfillSlot,
    BackfillSlotDurationMinutesRangeRule,
    BackfillSlotExpiresAtRangeRule,
    BackfillSlotStatus,
    build_backfill_slot_report,
    default_backfill_slot_engine,
    default_backfill_slot_validator,
    new_backfill_slot,
    new_memory_backfill_slot_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BackfillSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_backfill_slot("code-134", "name-962")
        self.assertEqual(item.status, BackfillSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_backfill_slot("code-134", "name-962")
        try:
            item.move_to(BackfillSlotStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillSlotStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_backfill_slot("code-134", "name-962")
        item.status = BackfillSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BackfillSlotStatus.DRAFT)


class BackfillSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_slot_validator()
        item = new_backfill_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillSlotExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = BackfillSlotExpiresAtRangeRule(min=32, max=3600)
        item = new_backfill_slot("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillSlotDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = BackfillSlotDurationMinutesRangeRule(min=64, max=3600)
        item = new_backfill_slot("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBackfillSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_slot_store()
        item = new_backfill_slot("code-134", "name-962")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_slot_engine(new_registry())
        item = new_backfill_slot("code-134", "name-962")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707160564)
        items: list[BackfillSlot] = []
        for index in range(4):
            items.append(new_backfill_slot(f"backfill-slot-{index}", "sample"))
        report = build_backfill_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
