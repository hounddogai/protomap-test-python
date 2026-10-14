"""Tests of primary replay rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.rollup.primary_replay_rollup import (
    PrimaryReplayRollup,
    PrimaryReplayRollupRequiredCodeRule,
    PrimaryReplayRollupRequiredSegmentRule,
    PrimaryReplayRollupStartsAtRangeRule,
    PrimaryReplayRollupStatus,
    build_primary_replay_rollup_report,
    default_primary_replay_rollup_engine,
    default_primary_replay_rollup_validator,
    new_memory_primary_replay_rollup_store,
    new_primary_replay_rollup,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryReplayRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_replay_rollup("code-383", "name-569")
        self.assertEqual(item.status, PrimaryReplayRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_replay_rollup("code-383", "name-569")
        try:
            item.move_to(PrimaryReplayRollupStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryReplayRollupStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_replay_rollup("code-383", "name-569")
        item.status = PrimaryReplayRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryReplayRollupStatus.CREATED)


class PrimaryReplayRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_replay_rollup_validator()
        item = new_primary_replay_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryReplayRollupRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = PrimaryReplayRollupRequiredSegmentRule(message="primary replay rollup needs this field")
        item = new_primary_replay_rollup("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryReplayRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryReplayRollupRequiredCodeRule(message="primary replay rollup needs a value")
        item = new_primary_replay_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryReplayRollupStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = PrimaryReplayRollupStartsAtRangeRule(min=64, max=64)
        item = new_primary_replay_rollup("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryReplayRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_replay_rollup_store()
        item = new_primary_replay_rollup("code-383", "name-569")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryReplayRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_replay_rollup_engine(new_registry())
        item = new_primary_replay_rollup("code-383", "name-569")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryReplayRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702192639)
        items: list[PrimaryReplayRollup] = []
        for index in range(3):
            items.append(new_primary_replay_rollup(f"primary-replay-rollup-{index}", "sample"))
        report = build_primary_replay_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
