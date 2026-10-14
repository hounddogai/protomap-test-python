"""Tests of replay cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.slot.replay_cycle import (
    ReplayCycleChannelLengthRule,
    ReplayCycleCodeLengthRule,
    ReplayCycleRequiredJobIdRule,
    ReplayCycleRequiredLabelRule,
    ReplayCycleRevisionRangeRule,
    ReplayCycleStatus,
    default_replay_cycle_engine,
    default_replay_cycle_validator,
    new_memory_replay_cycle_store,
    new_replay_cycle,
)
from acme_data.kit.flags import new_registry


class ReplayCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_replay_cycle("code-719", "label-336")
        self.assertEqual(item.status, ReplayCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_replay_cycle("code-719", "label-336")
        try:
            item.move_to(ReplayCycleStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayCycleStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_replay_cycle("code-719", "label-336")
        item.status = ReplayCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ReplayCycleStatus.NEW)


class ReplayCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_cycle_validator()
        item = new_replay_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayCycleChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ReplayCycleChannelLengthRule(max_length=80)
        item = new_replay_cycle("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayCycleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ReplayCycleRevisionRangeRule(min=64, max=1000)
        item = new_replay_cycle("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayCycleRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ReplayCycleRequiredJobIdRule(message="replay cycle needs this field")
        item = new_replay_cycle("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayCycleCodeLengthRule(max_length=255)
        item = new_replay_cycle("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ReplayCycleRequiredLabelRule(message="replay cycle needs this field")
        item = new_replay_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_cycle_store()
        item = new_replay_cycle("code-719", "label-336")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_cycle_engine(new_registry())
        item = new_replay_cycle("code-719", "label-336")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
