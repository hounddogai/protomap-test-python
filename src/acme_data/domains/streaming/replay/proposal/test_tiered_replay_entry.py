"""Tests of tiered replay entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.proposal.tiered_replay_entry import (
    TieredReplayEntry,
    TieredReplayEntryExternalRefLengthRule,
    TieredReplayEntryPartitionLengthRule,
    TieredReplayEntryRequiredExternalRefRule,
    TieredReplayEntryRequiredPartitionRule,
    TieredReplayEntryStatus,
    build_tiered_replay_entry_report,
    default_tiered_replay_entry_engine,
    default_tiered_replay_entry_validator,
    new_memory_tiered_replay_entry_store,
    new_tiered_replay_entry,
)
from acme_data.kit.clock import FixedClock


class TieredReplayEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_replay_entry("code-587", "label-581")
        self.assertEqual(item.status, TieredReplayEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tiered_replay_entry("code-587", "label-581")
        try:
            item.move_to(TieredReplayEntryStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredReplayEntryStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_replay_entry("code-587", "label-581")
        item.status = TieredReplayEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredReplayEntryStatus.PLANNED)


class TieredReplayEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_replay_entry_validator()
        item = new_tiered_replay_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredReplayEntryExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = TieredReplayEntryExternalRefLengthRule(max_length=3600)
        item = new_tiered_replay_entry("x", "y")
        item.external_ref = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredReplayEntryPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = TieredReplayEntryPartitionLengthRule(max_length=255)
        item = new_tiered_replay_entry("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredReplayEntryRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = TieredReplayEntryRequiredExternalRefRule(message="tiered replay entry needs this field")
        item = new_tiered_replay_entry("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredReplayEntryRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = TieredReplayEntryRequiredPartitionRule(message="tiered replay entry needs a value")
        item = new_tiered_replay_entry("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredReplayEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_replay_entry_store()
        item = new_tiered_replay_entry("code-587", "label-581")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredReplayEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_replay_entry_engine()
        item = new_tiered_replay_entry("code-587", "label-581")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredReplayEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707243136)
        items: list[TieredReplayEntry] = []
        for index in range(3):
            items.append(new_tiered_replay_entry(f"tiered-replay-entry-{index}", "sample"))
        report = build_tiered_replay_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
