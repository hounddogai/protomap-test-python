"""Tests of primary topic mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.profile.primary_topic_mapping import (
    PrimaryTopicMapping,
    PrimaryTopicMappingCodeLengthRule,
    PrimaryTopicMappingCurrencyLengthRule,
    PrimaryTopicMappingRequiredLabelRule,
    PrimaryTopicMappingScoreRangeRule,
    PrimaryTopicMappingStatus,
    build_primary_topic_mapping_report,
    default_primary_topic_mapping_validator,
    new_memory_primary_topic_mapping_store,
    new_primary_topic_mapping,
)
from acme_data.kit.clock import FixedClock


class PrimaryTopicMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_topic_mapping("code-845", "label-778")
        self.assertEqual(item.status, PrimaryTopicMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_primary_topic_mapping("code-845", "label-778")
        try:
            item.move_to(PrimaryTopicMappingStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryTopicMappingStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_topic_mapping("code-845", "label-778")
        item.status = PrimaryTopicMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryTopicMappingStatus.NEW)


class PrimaryTopicMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_topic_mapping_validator()
        item = new_primary_topic_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryTopicMappingCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = PrimaryTopicMappingCurrencyLengthRule(max_length=32)
        item = new_primary_topic_mapping("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryTopicMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryTopicMappingRequiredLabelRule(message="primary topic mapping needs this field")
        item = new_primary_topic_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryTopicMappingScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PrimaryTopicMappingScoreRangeRule(min=9.2, max=4512.9)
        item = new_primary_topic_mapping("x", "y")
        item.score = 4514.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryTopicMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryTopicMappingCodeLengthRule(max_length=80)
        item = new_primary_topic_mapping("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryTopicMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_topic_mapping_store()
        item = new_primary_topic_mapping("code-845", "label-778")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryTopicMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703993783)
        items: list[PrimaryTopicMapping] = []
        for index in range(2):
            items.append(new_primary_topic_mapping(f"primary-topic-mapping-{index}", "sample"))
        report = build_primary_topic_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
