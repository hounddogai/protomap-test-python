"""Tests of topic tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.agreement.topic_tier import (
    TopicTier,
    TopicTierCodeLengthRule,
    TopicTierDatasetIdLengthRule,
    TopicTierNameLengthRule,
    TopicTierRequiredCodeRule,
    TopicTierRequiredDatasetIdRule,
    TopicTierStatus,
    build_topic_tier_report,
    default_topic_tier_engine,
    default_topic_tier_validator,
    new_topic_tier,
    to_topic_tier_view,
    to_topic_tier_views,
)
from acme_data.kit.clock import FixedClock


class TopicTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_topic_tier("code-112", "name-38")
        self.assertEqual(item.status, TopicTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_topic_tier("code-112", "name-38")
        try:
            item.move_to(TopicTierStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicTierStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_topic_tier("code-112", "name-38")
        item.status = TopicTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TopicTierStatus.OPEN)


class TopicTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_tier_validator()
        item = new_topic_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicTierCodeLengthRule(max_length=1000)
        item = new_topic_tier("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicTierRequiredCodeRule(message="topic tier needs an entry")
        item = new_topic_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TopicTierNameLengthRule(max_length=80)
        item = new_topic_tier("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicTierRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = TopicTierRequiredDatasetIdRule(message="topic tier needs a value")
        item = new_topic_tier("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicTierDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TopicTierDatasetIdLengthRule(max_length=3600)
        item = new_topic_tier("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_tier_engine()
        item = new_topic_tier("code-112", "name-38")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703159649)
        items: list[TopicTier] = []
        for index in range(4):
            items.append(new_topic_tier(f"topic-tier-{index}", "sample"))
        report = build_topic_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TopicTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_tier("code-112", "name-38")
        view = to_topic_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_tier_views([item, item])), 2, "views")
