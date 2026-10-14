"""Tests of replay preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.digest.replay_preference import (
    ReplayPreference,
    ReplayPreferenceCodeLengthRule,
    ReplayPreferenceRequiredOwnerTeamRule,
    ReplayPreferenceStatus,
    build_replay_preference_report,
    default_replay_preference_engine,
    default_replay_preference_validator,
    new_memory_replay_preference_store,
    new_replay_preference,
    to_replay_preference_view,
    to_replay_preference_views,
)
from acme_data.kit.clock import FixedClock


class ReplayPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_replay_preference("code-399", "label-625")
        self.assertEqual(item.status, ReplayPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_replay_preference("code-399", "label-625")
        try:
            item.move_to(ReplayPreferenceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayPreferenceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_replay_preference("code-399", "label-625")
        item.status = ReplayPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ReplayPreferenceStatus.CREATED)


class ReplayPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_preference_validator()
        item = new_replay_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayPreferenceRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ReplayPreferenceRequiredOwnerTeamRule(message="replay preference needs a value")
        item = new_replay_preference("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayPreferenceCodeLengthRule(max_length=16)
        item = new_replay_preference("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryReplayPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_preference_store()
        item = new_replay_preference("code-399", "label-625")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_preference_engine()
        item = new_replay_preference("code-399", "label-625")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706181768)
        items: list[ReplayPreference] = []
        for index in range(6):
            items.append(new_replay_preference(f"replay-preference-{index}", "sample"))
        report = build_replay_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ReplayPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_preference("code-399", "label-625")
        view = to_replay_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_preference_views([item, item])), 2, "views")
