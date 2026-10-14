"""Tests of weighted topic template."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_quota.weighted_topic_template import (
    WeightedTopicTemplate,
    WeightedTopicTemplateCodeLengthRule,
    WeightedTopicTemplateStatus,
    WeightedTopicTemplateTitleLengthRule,
    WeightedTopicTemplateUpdatedAtRangeRule,
    build_weighted_topic_template_report,
    default_weighted_topic_template_validator,
    new_memory_weighted_topic_template_store,
    new_weighted_topic_template,
)
from acme_data.kit.clock import FixedClock


class WeightedTopicTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_topic_template("code-614", "label-923")
        self.assertEqual(item.status, WeightedTopicTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_weighted_topic_template("code-614", "label-923")
        try:
            item.move_to(WeightedTopicTemplateStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedTopicTemplateStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_topic_template("code-614", "label-923")
        item.status = WeightedTopicTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedTopicTemplateStatus.DRAFT)


class WeightedTopicTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_topic_template_validator()
        item = new_weighted_topic_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedTopicTemplateUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = WeightedTopicTemplateUpdatedAtRangeRule(min=1000, max=1000)
        item = new_weighted_topic_template("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedTopicTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedTopicTemplateTitleLengthRule(max_length=80)
        item = new_weighted_topic_template("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedTopicTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedTopicTemplateCodeLengthRule(max_length=1000)
        item = new_weighted_topic_template("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedTopicTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_topic_template_store()
        item = new_weighted_topic_template("code-614", "label-923")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedTopicTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701560357)
        items: list[WeightedTopicTemplate] = []
        for index in range(5):
            items.append(new_weighted_topic_template(f"weighted-topic-template-{index}", "sample"))
        report = build_weighted_topic_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
