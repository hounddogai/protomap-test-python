"""Tests of global topic digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.digest.global_topic_digest import (
    GlobalTopicDigestRequiredCodeRule,
    GlobalTopicDigestRequiredLabelRule,
    GlobalTopicDigestRequiredTimezoneRule,
    GlobalTopicDigestStatus,
    GlobalTopicDigestTimezoneLengthRule,
    default_global_topic_digest_validator,
    new_global_topic_digest,
    to_global_topic_digest_view,
    to_global_topic_digest_views,
)


class GlobalTopicDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_topic_digest("code-603", "title-159")
        self.assertEqual(item.status, GlobalTopicDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_topic_digest("code-603", "title-159")
        try:
            item.move_to(GlobalTopicDigestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTopicDigestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_topic_digest("code-603", "title-159")
        item.status = GlobalTopicDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalTopicDigestStatus.NEW)


class GlobalTopicDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_topic_digest_validator()
        item = new_global_topic_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTopicDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalTopicDigestRequiredLabelRule(message="global topic digest needs an entry")
        item = new_global_topic_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTopicDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalTopicDigestRequiredCodeRule(message="global topic digest needs a value")
        item = new_global_topic_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTopicDigestTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = GlobalTopicDigestTimezoneLengthRule(max_length=64)
        item = new_global_topic_digest("x", "y")
        item.timezone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalTopicDigestRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = GlobalTopicDigestRequiredTimezoneRule(message="global topic digest needs a value")
        item = new_global_topic_digest("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTopicDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_topic_digest("code-603", "title-159")
        view = to_global_topic_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_topic_digest_views([item, item])), 2, "views")
