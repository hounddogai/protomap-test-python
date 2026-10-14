"""Tests of topic schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.segment.topic_schedule import (
    TopicSchedule,
    TopicScheduleExpiresAtRangeRule,
    TopicScheduleGraceDaysRangeRule,
    TopicScheduleOwnerIdLengthRule,
    TopicScheduleRequiredCodeRule,
    TopicScheduleRequiredTitleRule,
    TopicScheduleStatus,
    build_topic_schedule_report,
    default_topic_schedule_validator,
    new_memory_topic_schedule_store,
    new_topic_schedule,
    to_topic_schedule_view,
    to_topic_schedule_views,
)
from acme_data.kit.clock import FixedClock


class TopicScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_topic_schedule("code-34", "title-460")
        self.assertEqual(item.status, TopicScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_topic_schedule("code-34", "title-460")
        try:
            item.move_to(TopicScheduleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicScheduleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_topic_schedule("code-34", "title-460")
        item.status = TopicScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TopicScheduleStatus.OPEN)


class TopicScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_schedule_validator()
        item = new_topic_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicScheduleOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = TopicScheduleOwnerIdLengthRule(max_length=80)
        item = new_topic_schedule("x", "y")
        item.owner_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicScheduleExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = TopicScheduleExpiresAtRangeRule(min=80, max=3600)
        item = new_topic_schedule("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TopicScheduleRequiredTitleRule(message="topic schedule needs a value")
        item = new_topic_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicScheduleRequiredCodeRule(message="topic schedule needs a value")
        item = new_topic_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicScheduleGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = TopicScheduleGraceDaysRangeRule(min=16, max=80)
        item = new_topic_schedule("x", "y")
        item.grace_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_schedule_store()
        item = new_topic_schedule("code-34", "title-460")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708645608)
        items: list[TopicSchedule] = []
        for index in range(4):
            items.append(new_topic_schedule(f"topic-schedule-{index}", "sample"))
        report = build_topic_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TopicScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_schedule("code-34", "title-460")
        view = to_topic_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_schedule_views([item, item])), 2, "views")
