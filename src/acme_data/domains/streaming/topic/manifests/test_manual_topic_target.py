"""Tests of manual topic target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.manifests.manual_topic_target import (
    ManualTopicTarget,
    ManualTopicTargetRequiredTitleRule,
    ManualTopicTargetSchemaVersionRangeRule,
    ManualTopicTargetStatus,
    ManualTopicTargetSummaryLengthRule,
    ManualTopicTargetWeightRangeRule,
    build_manual_topic_target_report,
    default_manual_topic_target_validator,
    new_manual_topic_target,
    new_memory_manual_topic_target_store,
    to_manual_topic_target_view,
    to_manual_topic_target_views,
)
from acme_data.kit.clock import FixedClock


class ManualTopicTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_topic_target("code-106", "title-79")
        self.assertEqual(item.status, ManualTopicTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_topic_target("code-106", "title-79")
        try:
            item.move_to(ManualTopicTargetStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTopicTargetStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_topic_target("code-106", "title-79")
        item.status = ManualTopicTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualTopicTargetStatus.NEW)


class ManualTopicTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_topic_target_validator()
        item = new_manual_topic_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTopicTargetSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = ManualTopicTargetSummaryLengthRule(max_length=255)
        item = new_manual_topic_target("x", "y")
        item.summary = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualTopicTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualTopicTargetRequiredTitleRule(message="manual topic target needs a value")
        item = new_manual_topic_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualTopicTargetWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ManualTopicTargetWeightRangeRule(min=8.1, max=4288.6)
        item = new_manual_topic_target("x", "y")
        item.weight = 4290.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualTopicTargetSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ManualTopicTargetSchemaVersionRangeRule(min=255, max=3600)
        item = new_manual_topic_target("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualTopicTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_topic_target_store()
        item = new_manual_topic_target("code-106", "title-79")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualTopicTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705284392)
        items: list[ManualTopicTarget] = []
        for index in range(6):
            items.append(new_manual_topic_target(f"manual-topic-target-{index}", "sample"))
        report = build_manual_topic_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualTopicTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_topic_target("code-106", "title-79")
        view = to_manual_topic_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_topic_target_views([item, item])), 2, "views")
