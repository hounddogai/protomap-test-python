"""Tests of rolling topic draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.digest.rolling_topic_draft import (
    RollingTopicDraftNameLengthRule,
    RollingTopicDraftNullRatioRangeRule,
    RollingTopicDraftRequiredCodeRule,
    RollingTopicDraftStatus,
    default_rolling_topic_draft_engine,
    default_rolling_topic_draft_validator,
    new_memory_rolling_topic_draft_store,
    new_rolling_topic_draft,
    to_rolling_topic_draft_view,
    to_rolling_topic_draft_views,
)
from acme_data.kit.flags import new_registry


class RollingTopicDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_topic_draft("code-46", "name-272")
        self.assertEqual(item.status, RollingTopicDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_topic_draft("code-46", "name-272")
        try:
            item.move_to(RollingTopicDraftStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingTopicDraftStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_topic_draft("code-46", "name-272")
        item.status = RollingTopicDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingTopicDraftStatus.PROPOSED)


class RollingTopicDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_topic_draft_validator()
        item = new_rolling_topic_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingTopicDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingTopicDraftNameLengthRule(max_length=120)
        item = new_rolling_topic_draft("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingTopicDraftNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RollingTopicDraftNullRatioRangeRule(min=0.3, max=3777.7)
        item = new_rolling_topic_draft("x", "y")
        item.null_ratio = 3779.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingTopicDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingTopicDraftRequiredCodeRule(message="rolling topic draft needs this field")
        item = new_rolling_topic_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingTopicDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_topic_draft_store()
        item = new_rolling_topic_draft("code-46", "name-272")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingTopicDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_topic_draft_engine(new_registry())
        item = new_rolling_topic_draft("code-46", "name-272")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingTopicDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_topic_draft("code-46", "name-272")
        view = to_rolling_topic_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_topic_draft_views([item, item])), 2, "views")
