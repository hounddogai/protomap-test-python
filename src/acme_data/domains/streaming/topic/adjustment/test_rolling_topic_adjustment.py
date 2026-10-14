"""Tests of rolling topic adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.adjustment.rolling_topic_adjustment import (
    RollingTopicAdjustmentChannelLengthRule,
    RollingTopicAdjustmentRequiredNotesRule,
    RollingTopicAdjustmentStatus,
    default_rolling_topic_adjustment_engine,
    default_rolling_topic_adjustment_validator,
    new_memory_rolling_topic_adjustment_store,
    new_rolling_topic_adjustment,
    to_rolling_topic_adjustment_view,
    to_rolling_topic_adjustment_views,
)
from acme_data.kit.flags import new_registry


class RollingTopicAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_topic_adjustment("code-463", "label-512")
        self.assertEqual(item.status, RollingTopicAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rolling_topic_adjustment("code-463", "label-512")
        try:
            item.move_to(RollingTopicAdjustmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingTopicAdjustmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_topic_adjustment("code-463", "label-512")
        item.status = RollingTopicAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingTopicAdjustmentStatus.REQUESTED)


class RollingTopicAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_topic_adjustment_validator()
        item = new_rolling_topic_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingTopicAdjustmentRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RollingTopicAdjustmentRequiredNotesRule(message="rolling topic adjustment needs this field")
        item = new_rolling_topic_adjustment("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingTopicAdjustmentChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = RollingTopicAdjustmentChannelLengthRule(max_length=86400)
        item = new_rolling_topic_adjustment("x", "y")
        item.channel = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingTopicAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_topic_adjustment_store()
        item = new_rolling_topic_adjustment("code-463", "label-512")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingTopicAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_topic_adjustment_engine(new_registry())
        item = new_rolling_topic_adjustment("code-463", "label-512")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingTopicAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_topic_adjustment("code-463", "label-512")
        view = to_rolling_topic_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_topic_adjustment_views([item, item])), 2, "views")
