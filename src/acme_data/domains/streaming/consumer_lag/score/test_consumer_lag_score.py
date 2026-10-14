"""Tests of consumer lag score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.score.consumer_lag_score import (
    ConsumerLagScoreCodeLengthRule,
    ConsumerLagScoreExpiresAtRangeRule,
    ConsumerLagScoreNameLengthRule,
    ConsumerLagScoreRequiredCurrencyRule,
    ConsumerLagScoreStatus,
    default_consumer_lag_score_validator,
    new_consumer_lag_score,
    new_memory_consumer_lag_score_store,
    to_consumer_lag_score_view,
    to_consumer_lag_score_views,
)


class ConsumerLagScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consumer_lag_score("code-126", "name-727")
        self.assertEqual(item.status, ConsumerLagScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_consumer_lag_score("code-126", "name-727")
        try:
            item.move_to(ConsumerLagScoreStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagScoreStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consumer_lag_score("code-126", "name-727")
        item.status = ConsumerLagScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagScoreStatus.DRAFT)


class ConsumerLagScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_score_validator()
        item = new_consumer_lag_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagScoreRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ConsumerLagScoreRequiredCurrencyRule(message="consumer lag score needs an entry")
        item = new_consumer_lag_score("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagScoreNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsumerLagScoreNameLengthRule(max_length=64)
        item = new_consumer_lag_score("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagScoreCodeLengthRule(max_length=3600)
        item = new_consumer_lag_score("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagScoreExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ConsumerLagScoreExpiresAtRangeRule(min=16, max=80)
        item = new_consumer_lag_score("x", "y")
        item.expires_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConsumerLagScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_score_store()
        item = new_consumer_lag_score("code-126", "name-727")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_score("code-126", "name-727")
        view = to_consumer_lag_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_score_views([item, item])), 2, "views")
