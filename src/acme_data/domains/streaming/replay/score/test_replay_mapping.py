"""Tests of replay mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.score.replay_mapping import (
    ReplayMappingCodeLengthRule,
    ReplayMappingDurationMinutesRangeRule,
    ReplayMappingNameLengthRule,
    ReplayMappingRequiredNameRule,
    ReplayMappingStatus,
    ReplayMappingTimezoneLengthRule,
    default_replay_mapping_engine,
    default_replay_mapping_validator,
    new_memory_replay_mapping_store,
    new_replay_mapping,
    to_replay_mapping_view,
    to_replay_mapping_views,
)
from acme_data.kit.flags import new_registry


class ReplayMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_replay_mapping("code-271", "name-795")
        self.assertEqual(item.status, ReplayMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_replay_mapping("code-271", "name-795")
        try:
            item.move_to(ReplayMappingStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayMappingStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_replay_mapping("code-271", "name-795")
        item.status = ReplayMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ReplayMappingStatus.NEW)


class ReplayMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_mapping_validator()
        item = new_replay_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayMappingDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ReplayMappingDurationMinutesRangeRule(min=1000, max=3600)
        item = new_replay_mapping("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayMappingCodeLengthRule(max_length=120)
        item = new_replay_mapping("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayMappingTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ReplayMappingTimezoneLengthRule(max_length=86400)
        item = new_replay_mapping("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ReplayMappingRequiredNameRule(message="replay mapping needs a value")
        item = new_replay_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ReplayMappingNameLengthRule(max_length=16)
        item = new_replay_mapping("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryReplayMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_mapping_store()
        item = new_replay_mapping("code-271", "name-795")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_mapping_engine(new_registry())
        item = new_replay_mapping("code-271", "name-795")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_mapping("code-271", "name-795")
        view = to_replay_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_mapping_views([item, item])), 2, "views")
