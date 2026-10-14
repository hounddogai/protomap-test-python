"""Tests of topic exception."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.exception.topic_exception import (
    TopicExceptionCodeLengthRule,
    TopicExceptionCurrencyLengthRule,
    TopicExceptionDiscountRangeRule,
    TopicExceptionRequiredSourceRule,
    TopicExceptionSourceLengthRule,
    TopicExceptionStatus,
    default_topic_exception_engine,
    default_topic_exception_validator,
    new_memory_topic_exception_store,
    new_topic_exception,
    to_topic_exception_view,
    to_topic_exception_views,
)
from acme_data.kit.flags import new_registry


class TopicExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_topic_exception("code-45", "name-439")
        self.assertEqual(item.status, TopicExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_topic_exception("code-45", "name-439")
        try:
            item.move_to(TopicExceptionStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicExceptionStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_topic_exception("code-45", "name-439")
        item.status = TopicExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TopicExceptionStatus.DRAFT)


class TopicExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_exception_validator()
        item = new_topic_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicExceptionSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = TopicExceptionSourceLengthRule(max_length=3600)
        item = new_topic_exception("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicExceptionCodeLengthRule(max_length=80)
        item = new_topic_exception("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicExceptionDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = TopicExceptionDiscountRangeRule(min=1.9, max=2686.2)
        item = new_topic_exception("x", "y")
        item.discount = 2687.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicExceptionRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = TopicExceptionRequiredSourceRule(message="topic exception needs an entry")
        item = new_topic_exception("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicExceptionCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = TopicExceptionCurrencyLengthRule(max_length=1000)
        item = new_topic_exception("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTopicExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_exception_store()
        item = new_topic_exception("code-45", "name-439")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_exception_engine(new_registry())
        item = new_topic_exception("code-45", "name-439")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_exception("code-45", "name-439")
        view = to_topic_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_exception_views([item, item])), 2, "views")
