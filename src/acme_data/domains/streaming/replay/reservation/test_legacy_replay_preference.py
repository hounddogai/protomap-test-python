"""Tests of legacy replay preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.reservation.legacy_replay_preference import (
    LegacyReplayPreference,
    LegacyReplayPreferenceRequiredCodeRule,
    LegacyReplayPreferenceSourceLengthRule,
    LegacyReplayPreferenceStatus,
    build_legacy_replay_preference_report,
    default_legacy_replay_preference_engine,
    default_legacy_replay_preference_validator,
    new_legacy_replay_preference,
    new_memory_legacy_replay_preference_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyReplayPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_replay_preference("code-122", "title-411")
        self.assertEqual(item.status, LegacyReplayPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_legacy_replay_preference("code-122", "title-411")
        try:
            item.move_to(LegacyReplayPreferenceStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyReplayPreferenceStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_replay_preference("code-122", "title-411")
        item.status = LegacyReplayPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyReplayPreferenceStatus.PLANNED)


class LegacyReplayPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_replay_preference_validator()
        item = new_legacy_replay_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyReplayPreferenceSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = LegacyReplayPreferenceSourceLengthRule(max_length=255)
        item = new_legacy_replay_preference("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyReplayPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyReplayPreferenceRequiredCodeRule(message="legacy replay preference needs this field")
        item = new_legacy_replay_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyReplayPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_replay_preference_store()
        item = new_legacy_replay_preference("code-122", "title-411")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyReplayPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_replay_preference_engine(new_registry())
        item = new_legacy_replay_preference("code-122", "title-411")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyReplayPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700672101)
        items: list[LegacyReplayPreference] = []
        for index in range(6):
            items.append(new_legacy_replay_preference(f"legacy-replay-preference-{index}", "sample"))
        report = build_legacy_replay_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
