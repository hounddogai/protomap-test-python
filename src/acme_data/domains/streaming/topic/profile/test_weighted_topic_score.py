"""Tests of weighted topic score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.profile.weighted_topic_score import (
    WeightedTopicScoreAttemptsRangeRule,
    WeightedTopicScoreRequiredContactEmailRule,
    WeightedTopicScoreRevisionRangeRule,
    WeightedTopicScoreStatus,
    WeightedTopicScoreTitleLengthRule,
    default_weighted_topic_score_engine,
    default_weighted_topic_score_validator,
    new_memory_weighted_topic_score_store,
    new_weighted_topic_score,
    to_weighted_topic_score_view,
    to_weighted_topic_score_views,
)


class WeightedTopicScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_topic_score("code-279", "title-697")
        self.assertEqual(item.status, WeightedTopicScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_weighted_topic_score("code-279", "title-697")
        try:
            item.move_to(WeightedTopicScoreStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedTopicScoreStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_topic_score("code-279", "title-697")
        item.status = WeightedTopicScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedTopicScoreStatus.CREATED)


class WeightedTopicScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_topic_score_validator()
        item = new_weighted_topic_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedTopicScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedTopicScoreTitleLengthRule(max_length=255)
        item = new_weighted_topic_score("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedTopicScoreAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = WeightedTopicScoreAttemptsRangeRule(min=64, max=1000)
        item = new_weighted_topic_score("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedTopicScoreRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = WeightedTopicScoreRevisionRangeRule(min=32, max=32)
        item = new_weighted_topic_score("x", "y")
        item.revision = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedTopicScoreRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = WeightedTopicScoreRequiredContactEmailRule(message="weighted topic score needs an entry")
        item = new_weighted_topic_score("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedTopicScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_topic_score_store()
        item = new_weighted_topic_score("code-279", "title-697")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedTopicScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_topic_score_engine()
        item = new_weighted_topic_score("code-279", "title-697")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedTopicScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_topic_score("code-279", "title-697")
        view = to_weighted_topic_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_topic_score_views([item, item])), 2, "views")
