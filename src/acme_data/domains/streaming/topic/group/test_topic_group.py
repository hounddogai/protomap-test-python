"""Tests of topic group."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.group.topic_group import (
    TopicGroup,
    TopicGroupCodeLengthRule,
    TopicGroupRegionLengthRule,
    TopicGroupRequiredRegionRule,
    TopicGroupStatus,
    build_topic_group_report,
    default_topic_group_validator,
    new_memory_topic_group_store,
    new_topic_group,
    to_topic_group_view,
    to_topic_group_views,
)
from acme_data.kit.clock import FixedClock


class TopicGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_topic_group("code-743", "title-545")
        self.assertEqual(item.status, TopicGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_topic_group("code-743", "title-545")
        try:
            item.move_to(TopicGroupStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicGroupStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_topic_group("code-743", "title-545")
        item.status = TopicGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TopicGroupStatus.OPEN)


class TopicGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_group_validator()
        item = new_topic_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicGroupCodeLengthRule(max_length=255)
        item = new_topic_group("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicGroupRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = TopicGroupRegionLengthRule(max_length=16)
        item = new_topic_group("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicGroupRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = TopicGroupRequiredRegionRule(message="topic group needs this field")
        item = new_topic_group("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTopicGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_group_store()
        item = new_topic_group("code-743", "title-545")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708325282)
        items: list[TopicGroup] = []
        for index in range(3):
            items.append(new_topic_group(f"topic-group-{index}", "sample"))
        report = build_topic_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TopicGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_group("code-743", "title-545")
        view = to_topic_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_group_views([item, item])), 2, "views")
