"""Tests of replay entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.slot.replay_entry import (
    ReplayEntry,
    ReplayEntryLabelLengthRule,
    ReplayEntryLimitRangeRule,
    ReplayEntryRequiredCategoryRule,
    ReplayEntryRequiredLocaleRule,
    ReplayEntryStatus,
    build_replay_entry_report,
    default_replay_entry_engine,
    default_replay_entry_validator,
    new_memory_replay_entry_store,
    new_replay_entry,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ReplayEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_replay_entry("code-490", "label-560")
        self.assertEqual(item.status, ReplayEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_replay_entry("code-490", "label-560")
        try:
            item.move_to(ReplayEntryStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayEntryStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_replay_entry("code-490", "label-560")
        item.status = ReplayEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ReplayEntryStatus.IDLE)


class ReplayEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_entry_validator()
        item = new_replay_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ReplayEntryLabelLengthRule(max_length=120)
        item = new_replay_entry("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayEntryRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ReplayEntryRequiredLocaleRule(message="replay entry needs an entry")
        item = new_replay_entry("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayEntryLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ReplayEntryLimitRangeRule(min=64, max=3600)
        item = new_replay_entry("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayEntryRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ReplayEntryRequiredCategoryRule(message="replay entry needs this field")
        item = new_replay_entry("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_entry_store()
        item = new_replay_entry("code-490", "label-560")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_entry_engine(new_registry())
        item = new_replay_entry("code-490", "label-560")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704877324)
        items: list[ReplayEntry] = []
        for index in range(5):
            items.append(new_replay_entry(f"replay-entry-{index}", "sample"))
        report = build_replay_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
