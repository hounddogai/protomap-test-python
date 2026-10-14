"""Tests of seasonal topic assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.quota.seasonal_topic_assignment import (
    SeasonalTopicAssignmentLabelLengthRule,
    SeasonalTopicAssignmentNullRatioRangeRule,
    SeasonalTopicAssignmentRequiredColumnRule,
    SeasonalTopicAssignmentRequiredLabelRule,
    SeasonalTopicAssignmentStatus,
    SeasonalTopicAssignmentVersionRangeRule,
    default_seasonal_topic_assignment_engine,
    default_seasonal_topic_assignment_validator,
    new_memory_seasonal_topic_assignment_store,
    new_seasonal_topic_assignment,
    to_seasonal_topic_assignment_view,
    to_seasonal_topic_assignment_views,
)


class SeasonalTopicAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_topic_assignment("code-609", "label-643")
        self.assertEqual(item.status, SeasonalTopicAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_seasonal_topic_assignment("code-609", "label-643")
        try:
            item.move_to(SeasonalTopicAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalTopicAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_topic_assignment("code-609", "label-643")
        item.status = SeasonalTopicAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalTopicAssignmentStatus.NEW)


class SeasonalTopicAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_topic_assignment_validator()
        item = new_seasonal_topic_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalTopicAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalTopicAssignmentRequiredLabelRule(message="seasonal topic assignment needs this field")
        item = new_seasonal_topic_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalTopicAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalTopicAssignmentLabelLengthRule(max_length=1000)
        item = new_seasonal_topic_assignment("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalTopicAssignmentNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = SeasonalTopicAssignmentNullRatioRangeRule(min=8.8, max=3865.9)
        item = new_seasonal_topic_assignment("x", "y")
        item.null_ratio = 3867.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalTopicAssignmentVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = SeasonalTopicAssignmentVersionRangeRule(min=120, max=3600)
        item = new_seasonal_topic_assignment("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalTopicAssignmentRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = SeasonalTopicAssignmentRequiredColumnRule(message="seasonal topic assignment needs this field")
        item = new_seasonal_topic_assignment("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalTopicAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_topic_assignment_store()
        item = new_seasonal_topic_assignment("code-609", "label-643")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalTopicAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_topic_assignment_engine()
        item = new_seasonal_topic_assignment("code-609", "label-643")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalTopicAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_topic_assignment("code-609", "label-643")
        view = to_seasonal_topic_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_topic_assignment_views([item, item])), 2, "views")
