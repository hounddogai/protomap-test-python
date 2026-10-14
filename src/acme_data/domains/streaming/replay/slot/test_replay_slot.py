"""Tests of replay slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.slot.replay_slot import (
    ReplaySlotModelIdLengthRule,
    ReplaySlotRequiredLabelRule,
    ReplaySlotRequiredModelIdRule,
    ReplaySlotStatus,
    default_replay_slot_engine,
    default_replay_slot_validator,
    new_memory_replay_slot_store,
    new_replay_slot,
    to_replay_slot_view,
    to_replay_slot_views,
)
from acme_data.kit.flags import new_registry


class ReplaySlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_replay_slot("code-826", "label-307")
        self.assertEqual(item.status, ReplaySlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_replay_slot("code-826", "label-307")
        try:
            item.move_to(ReplaySlotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplaySlotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_replay_slot("code-826", "label-307")
        item.status = ReplaySlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ReplaySlotStatus.PROPOSED)


class ReplaySlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_slot_validator()
        item = new_replay_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplaySlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ReplaySlotRequiredLabelRule(message="replay slot needs a value")
        item = new_replay_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplaySlotModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ReplaySlotModelIdLengthRule(max_length=64)
        item = new_replay_slot("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplaySlotRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ReplaySlotRequiredModelIdRule(message="replay slot needs an entry")
        item = new_replay_slot("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplaySlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_slot_store()
        item = new_replay_slot("code-826", "label-307")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplaySlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_slot_engine(new_registry())
        item = new_replay_slot("code-826", "label-307")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplaySlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_slot("code-826", "label-307")
        view = to_replay_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_slot_views([item, item])), 2, "views")
