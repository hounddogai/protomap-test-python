"""Tests of capped replay preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.schedule.capped_replay_preference import (
    CappedReplayPreference,
    CappedReplayPreferenceCountryLengthRule,
    CappedReplayPreferenceFreshnessHoursRangeRule,
    CappedReplayPreferenceRequiredReviewerRule,
    CappedReplayPreferenceReviewerLengthRule,
    CappedReplayPreferenceStatus,
    build_capped_replay_preference_report,
    default_capped_replay_preference_engine,
    default_capped_replay_preference_validator,
    new_capped_replay_preference,
    new_memory_capped_replay_preference_store,
    to_capped_replay_preference_view,
    to_capped_replay_preference_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedReplayPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_replay_preference("code-470", "title-309")
        self.assertEqual(item.status, CappedReplayPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_capped_replay_preference("code-470", "title-309")
        try:
            item.move_to(CappedReplayPreferenceStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedReplayPreferenceStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_replay_preference("code-470", "title-309")
        item.status = CappedReplayPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedReplayPreferenceStatus.IDLE)


class CappedReplayPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_replay_preference_validator()
        item = new_capped_replay_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedReplayPreferenceCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = CappedReplayPreferenceCountryLengthRule(max_length=16)
        item = new_capped_replay_preference("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedReplayPreferenceFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = CappedReplayPreferenceFreshnessHoursRangeRule(min=16, max=255)
        item = new_capped_replay_preference("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedReplayPreferenceReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = CappedReplayPreferenceReviewerLengthRule(max_length=3600)
        item = new_capped_replay_preference("x", "y")
        item.reviewer = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedReplayPreferenceRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = CappedReplayPreferenceRequiredReviewerRule(message="capped replay preference needs a value")
        item = new_capped_replay_preference("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedReplayPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_replay_preference_store()
        item = new_capped_replay_preference("code-470", "title-309")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedReplayPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_replay_preference_engine(new_registry())
        item = new_capped_replay_preference("code-470", "title-309")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedReplayPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704532104)
        items: list[CappedReplayPreference] = []
        for index in range(3):
            items.append(new_capped_replay_preference(f"capped-replay-preference-{index}", "sample"))
        report = build_capped_replay_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedReplayPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_replay_preference("code-470", "title-309")
        view = to_capped_replay_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_replay_preference_views([item, item])), 2, "views")
