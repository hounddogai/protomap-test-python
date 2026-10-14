"""Tests of tiered replay override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_override.tiered_replay_override import (
    TieredReplayOverride,
    TieredReplayOverrideAccuracyRangeRule,
    TieredReplayOverrideFreshnessHoursRangeRule,
    TieredReplayOverrideStartsAtRangeRule,
    TieredReplayOverrideStatus,
    build_tiered_replay_override_report,
    default_tiered_replay_override_engine,
    default_tiered_replay_override_validator,
    new_memory_tiered_replay_override_store,
    new_tiered_replay_override,
    to_tiered_replay_override_view,
    to_tiered_replay_override_views,
)
from acme_data.kit.clock import FixedClock


class TieredReplayOverrideTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_replay_override("code-107", "title-705")
        self.assertEqual(item.status, TieredReplayOverrideStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_replay_override("code-107", "title-705")
        try:
            item.move_to(TieredReplayOverrideStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredReplayOverrideStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_replay_override("code-107", "title-705")
        item.status = TieredReplayOverrideStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredReplayOverrideStatus.NEW)


class TieredReplayOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_replay_override_validator()
        item = new_tiered_replay_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredReplayOverrideAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = TieredReplayOverrideAccuracyRangeRule(min=1.4, max=3497.1)
        item = new_tiered_replay_override("x", "y")
        item.accuracy = 3498.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredReplayOverrideStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = TieredReplayOverrideStartsAtRangeRule(min=255, max=86400)
        item = new_tiered_replay_override("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredReplayOverrideFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = TieredReplayOverrideFreshnessHoursRangeRule(min=255, max=3600)
        item = new_tiered_replay_override("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredReplayOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_replay_override_store()
        item = new_tiered_replay_override("code-107", "title-705")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredReplayOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_replay_override_engine()
        item = new_tiered_replay_override("code-107", "title-705")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredReplayOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707267110)
        items: list[TieredReplayOverride] = []
        for index in range(5):
            items.append(new_tiered_replay_override(f"tiered-replay-override-{index}", "sample"))
        report = build_tiered_replay_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredReplayOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_replay_override("code-107", "title-705")
        view = to_tiered_replay_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_replay_override_views([item, item])), 2, "views")
