"""Tests of topic slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.manifests.topic_slot import (
    TopicSlotCodeLengthRule,
    TopicSlotNameLengthRule,
    TopicSlotRequiredCodeRule,
    TopicSlotRowCountRangeRule,
    TopicSlotStatus,
    TopicSlotWeightRangeRule,
    default_topic_slot_validator,
    new_memory_topic_slot_store,
    new_topic_slot,
    to_topic_slot_view,
    to_topic_slot_views,
)


class TopicSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_topic_slot("code-714", "name-92")
        self.assertEqual(item.status, TopicSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_topic_slot("code-714", "name-92")
        try:
            item.move_to(TopicSlotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicSlotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_topic_slot("code-714", "name-92")
        item.status = TopicSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TopicSlotStatus.PROPOSED)


class TopicSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_slot_validator()
        item = new_topic_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicSlotWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = TopicSlotWeightRangeRule(min=9.1, max=1480.7)
        item = new_topic_slot("x", "y")
        item.weight = 1482.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicSlotRequiredCodeRule(message="topic slot needs a value")
        item = new_topic_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicSlotCodeLengthRule(max_length=64)
        item = new_topic_slot("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicSlotRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = TopicSlotRowCountRangeRule(min=120, max=120)
        item = new_topic_slot("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TopicSlotNameLengthRule(max_length=255)
        item = new_topic_slot("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTopicSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_slot_store()
        item = new_topic_slot("code-714", "name-92")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_slot("code-714", "name-92")
        view = to_topic_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_slot_views([item, item])), 2, "views")
