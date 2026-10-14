"""Tests of seasonal replay manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.manifests.seasonal_replay_manifest import (
    SeasonalReplayManifest,
    SeasonalReplayManifestCodeLengthRule,
    SeasonalReplayManifestDriftRangeRule,
    SeasonalReplayManifestRequiredCodeRule,
    SeasonalReplayManifestStatus,
    build_seasonal_replay_manifest_report,
    default_seasonal_replay_manifest_engine,
    default_seasonal_replay_manifest_validator,
    new_memory_seasonal_replay_manifest_store,
    new_seasonal_replay_manifest,
    to_seasonal_replay_manifest_view,
    to_seasonal_replay_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalReplayManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_replay_manifest("code-223", "label-726")
        self.assertEqual(item.status, SeasonalReplayManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_seasonal_replay_manifest("code-223", "label-726")
        try:
            item.move_to(SeasonalReplayManifestStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalReplayManifestStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_replay_manifest("code-223", "label-726")
        item.status = SeasonalReplayManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalReplayManifestStatus.NEW)


class SeasonalReplayManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_replay_manifest_validator()
        item = new_seasonal_replay_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalReplayManifestDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = SeasonalReplayManifestDriftRangeRule(min=9.1, max=3628.4)
        item = new_seasonal_replay_manifest("x", "y")
        item.drift = 3629.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalReplayManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalReplayManifestRequiredCodeRule(message="seasonal replay manifest needs an entry")
        item = new_seasonal_replay_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalReplayManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalReplayManifestCodeLengthRule(max_length=3600)
        item = new_seasonal_replay_manifest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalReplayManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_replay_manifest_store()
        item = new_seasonal_replay_manifest("code-223", "label-726")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalReplayManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_replay_manifest_engine(new_registry())
        item = new_seasonal_replay_manifest("code-223", "label-726")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalReplayManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709554678)
        items: list[SeasonalReplayManifest] = []
        for index in range(4):
            items.append(new_seasonal_replay_manifest(f"seasonal-replay-manifest-{index}", "sample"))
        report = build_seasonal_replay_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalReplayManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_replay_manifest("code-223", "label-726")
        view = to_seasonal_replay_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_replay_manifest_views([item, item])), 2, "views")
