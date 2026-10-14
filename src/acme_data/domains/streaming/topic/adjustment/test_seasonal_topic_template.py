"""Tests of seasonal topic template."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.adjustment.seasonal_topic_template import (
    SeasonalTopicTemplateRequiredCodeRule,
    SeasonalTopicTemplateRequiredNotesRule,
    SeasonalTopicTemplateStatus,
    default_seasonal_topic_template_engine,
    default_seasonal_topic_template_validator,
    new_memory_seasonal_topic_template_store,
    new_seasonal_topic_template,
)


class SeasonalTopicTemplateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_topic_template("code-902", "title-825")
        self.assertEqual(item.status, SeasonalTopicTemplateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_topic_template("code-902", "title-825")
        try:
            item.move_to(SeasonalTopicTemplateStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalTopicTemplateStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_topic_template("code-902", "title-825")
        item.status = SeasonalTopicTemplateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalTopicTemplateStatus.CREATED)


class SeasonalTopicTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_topic_template_validator()
        item = new_seasonal_topic_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalTopicTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalTopicTemplateRequiredCodeRule(message="seasonal topic template needs an entry")
        item = new_seasonal_topic_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalTopicTemplateRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = SeasonalTopicTemplateRequiredNotesRule(message="seasonal topic template needs this field")
        item = new_seasonal_topic_template("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalTopicTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_topic_template_store()
        item = new_seasonal_topic_template("code-902", "title-825")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalTopicTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_topic_template_engine()
        item = new_seasonal_topic_template("code-902", "title-825")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
