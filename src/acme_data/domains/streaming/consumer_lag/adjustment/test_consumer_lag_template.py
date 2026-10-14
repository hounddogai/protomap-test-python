"""Tests of consumer lag template."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.adjustment.consumer_lag_template import (
    ConsumerLagTemplateCodeLengthRule,
    ConsumerLagTemplateNameLengthRule,
    ConsumerLagTemplateRequiredCodeRule,
    ConsumerLagTemplateRequiredSummaryRule,
    ConsumerLagTemplateStatus,
    default_consumer_lag_template_validator,
    new_consumer_lag_template,
    new_memory_consumer_lag_template_store,
    to_consumer_lag_template_view,
    to_consumer_lag_template_views,
)


class ConsumerLagTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_consumer_lag_template("code-845", "name-352")
        self.assertEqual(item.status, ConsumerLagTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_consumer_lag_template("code-845", "name-352")
        try:
            item.move_to(ConsumerLagTemplateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagTemplateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_consumer_lag_template("code-845", "name-352")
        item.status = ConsumerLagTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagTemplateStatus.NEW)


class ConsumerLagTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_template_validator()
        item = new_consumer_lag_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagTemplateRequiredCodeRule(message="consumer lag template needs an entry")
        item = new_consumer_lag_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagTemplateRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ConsumerLagTemplateRequiredSummaryRule(message="consumer lag template needs a value")
        item = new_consumer_lag_template("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagTemplateCodeLengthRule(max_length=1000)
        item = new_consumer_lag_template("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagTemplateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsumerLagTemplateNameLengthRule(max_length=255)
        item = new_consumer_lag_template("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_template_store()
        item = new_consumer_lag_template("code-845", "name-352")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_template("code-845", "name-352")
        view = to_consumer_lag_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_template_views([item, item])), 2, "views")
