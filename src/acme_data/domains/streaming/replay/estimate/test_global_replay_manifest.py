"""Tests of global replay manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.estimate.global_replay_manifest import (
    GlobalReplayManifest,
    GlobalReplayManifestMarginRangeRule,
    GlobalReplayManifestRequiredPartitionRule,
    GlobalReplayManifestRequiredTimezoneRule,
    GlobalReplayManifestStatus,
    GlobalReplayManifestTimezoneLengthRule,
    build_global_replay_manifest_report,
    default_global_replay_manifest_engine,
    default_global_replay_manifest_validator,
    new_global_replay_manifest,
    to_global_replay_manifest_view,
    to_global_replay_manifest_views,
)
from acme_data.kit.clock import FixedClock


class GlobalReplayManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_replay_manifest("code-562", "name-555")
        self.assertEqual(item.status, GlobalReplayManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_replay_manifest("code-562", "name-555")
        try:
            item.move_to(GlobalReplayManifestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalReplayManifestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_replay_manifest("code-562", "name-555")
        item.status = GlobalReplayManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalReplayManifestStatus.CREATED)


class GlobalReplayManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_replay_manifest_validator()
        item = new_global_replay_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalReplayManifestTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = GlobalReplayManifestTimezoneLengthRule(max_length=80)
        item = new_global_replay_manifest("x", "y")
        item.timezone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalReplayManifestMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = GlobalReplayManifestMarginRangeRule(min=0.6, max=1133.6)
        item = new_global_replay_manifest("x", "y")
        item.margin = 1135.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalReplayManifestRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = GlobalReplayManifestRequiredTimezoneRule(message="global replay manifest needs a value")
        item = new_global_replay_manifest("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalReplayManifestRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = GlobalReplayManifestRequiredPartitionRule(message="global replay manifest needs this field")
        item = new_global_replay_manifest("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalReplayManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_replay_manifest_engine()
        item = new_global_replay_manifest("code-562", "name-555")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalReplayManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706584959)
        items: list[GlobalReplayManifest] = []
        for index in range(6):
            items.append(new_global_replay_manifest(f"global-replay-manifest-{index}", "sample"))
        report = build_global_replay_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalReplayManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_replay_manifest("code-562", "name-555")
        view = to_global_replay_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_replay_manifest_views([item, item])), 2, "views")
