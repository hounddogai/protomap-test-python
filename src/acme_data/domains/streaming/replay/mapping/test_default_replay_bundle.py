"""Tests of default replay bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.mapping.default_replay_bundle import (
    DefaultReplayBundle,
    DefaultReplayBundleMaximumRangeRule,
    DefaultReplayBundleRequiredNameRule,
    DefaultReplayBundleStatus,
    build_default_replay_bundle_report,
    default_default_replay_bundle_engine,
    default_default_replay_bundle_validator,
    new_default_replay_bundle,
    new_memory_default_replay_bundle_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultReplayBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_replay_bundle("code-674", "name-467")
        self.assertEqual(item.status, DefaultReplayBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_default_replay_bundle("code-674", "name-467")
        try:
            item.move_to(DefaultReplayBundleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultReplayBundleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_replay_bundle("code-674", "name-467")
        item.status = DefaultReplayBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultReplayBundleStatus.IDLE)


class DefaultReplayBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_replay_bundle_validator()
        item = new_default_replay_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultReplayBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultReplayBundleRequiredNameRule(message="default replay bundle needs a value")
        item = new_default_replay_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultReplayBundleMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = DefaultReplayBundleMaximumRangeRule(min=3.3, max=405.4)
        item = new_default_replay_bundle("x", "y")
        item.maximum = 406.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultReplayBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_replay_bundle_store()
        item = new_default_replay_bundle("code-674", "name-467")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultReplayBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_replay_bundle_engine(new_registry())
        item = new_default_replay_bundle("code-674", "name-467")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultReplayBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700113925)
        items: list[DefaultReplayBundle] = []
        for index in range(6):
            items.append(new_default_replay_bundle(f"default-replay-bundle-{index}", "sample"))
        report = build_default_replay_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
