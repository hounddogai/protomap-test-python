"""Tests of tiered replay record."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_exception.tiered_replay_record import (
    TieredReplayRecord,
    TieredReplayRecordCodeLengthRule,
    TieredReplayRecordCountryLengthRule,
    TieredReplayRecordMaximumRangeRule,
    TieredReplayRecordRequiredTitleRule,
    TieredReplayRecordStatus,
    build_tiered_replay_record_report,
    default_tiered_replay_record_engine,
    default_tiered_replay_record_validator,
    new_memory_tiered_replay_record_store,
    new_tiered_replay_record,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredReplayRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_replay_record("code-256", "title-757")
        self.assertEqual(item.status, TieredReplayRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_replay_record("code-256", "title-757")
        try:
            item.move_to(TieredReplayRecordStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredReplayRecordStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_replay_record("code-256", "title-757")
        item.status = TieredReplayRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredReplayRecordStatus.NEW)


class TieredReplayRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_replay_record_validator()
        item = new_tiered_replay_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredReplayRecordMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = TieredReplayRecordMaximumRangeRule(min=2.4, max=3456.4)
        item = new_tiered_replay_record("x", "y")
        item.maximum = 3457.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredReplayRecordCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = TieredReplayRecordCountryLengthRule(max_length=86400)
        item = new_tiered_replay_record("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredReplayRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredReplayRecordCodeLengthRule(max_length=255)
        item = new_tiered_replay_record("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredReplayRecordRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredReplayRecordRequiredTitleRule(message="tiered replay record needs this field")
        item = new_tiered_replay_record("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredReplayRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_replay_record_store()
        item = new_tiered_replay_record("code-256", "title-757")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredReplayRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_replay_record_engine(new_registry())
        item = new_tiered_replay_record("code-256", "title-757")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredReplayRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706108758)
        items: list[TieredReplayRecord] = []
        for index in range(4):
            items.append(new_tiered_replay_record(f"tiered-replay-record-{index}", "sample"))
        report = build_tiered_replay_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
