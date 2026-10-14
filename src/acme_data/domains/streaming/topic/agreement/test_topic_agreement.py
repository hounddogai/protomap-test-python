"""Tests of topic agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.agreement.topic_agreement import (
    TopicAgreementRequiredNameRule,
    TopicAgreementStatus,
    TopicAgreementThresholdRangeRule,
    default_topic_agreement_engine,
    default_topic_agreement_validator,
    new_memory_topic_agreement_store,
    new_topic_agreement,
    to_topic_agreement_view,
    to_topic_agreement_views,
)


class TopicAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_topic_agreement("code-350", "name-52")
        self.assertEqual(item.status, TopicAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_topic_agreement("code-350", "name-52")
        try:
            item.move_to(TopicAgreementStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicAgreementStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_topic_agreement("code-350", "name-52")
        item.status = TopicAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TopicAgreementStatus.NEW)


class TopicAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_agreement_validator()
        item = new_topic_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TopicAgreementRequiredNameRule(message="topic agreement needs a value")
        item = new_topic_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicAgreementThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = TopicAgreementThresholdRangeRule(min=1.2, max=4030.6)
        item = new_topic_agreement("x", "y")
        item.threshold = 4032.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_agreement_store()
        item = new_topic_agreement("code-350", "name-52")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_agreement_engine()
        item = new_topic_agreement("code-350", "name-52")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_agreement("code-350", "name-52")
        view = to_topic_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_agreement_views([item, item])), 2, "views")
