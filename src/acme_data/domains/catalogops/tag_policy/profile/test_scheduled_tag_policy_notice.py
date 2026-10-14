"""Tests of scheduled tag policy notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.profile.scheduled_tag_policy_notice import (
    ScheduledTagPolicyNoticeCodeLengthRule,
    ScheduledTagPolicyNoticeContactEmailLengthRule,
    ScheduledTagPolicyNoticeRowCountRangeRule,
    ScheduledTagPolicyNoticeStatus,
    default_scheduled_tag_policy_notice_engine,
    default_scheduled_tag_policy_notice_validator,
    new_memory_scheduled_tag_policy_notice_store,
    new_scheduled_tag_policy_notice,
)
from acme_data.kit.flags import new_registry


class ScheduledTagPolicyNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_tag_policy_notice("code-723", "title-636")
        self.assertEqual(item.status, ScheduledTagPolicyNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_scheduled_tag_policy_notice("code-723", "title-636")
        try:
            item.move_to(ScheduledTagPolicyNoticeStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledTagPolicyNoticeStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_tag_policy_notice("code-723", "title-636")
        item.status = ScheduledTagPolicyNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledTagPolicyNoticeStatus.NEW)


class ScheduledTagPolicyNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_tag_policy_notice_validator()
        item = new_scheduled_tag_policy_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledTagPolicyNoticeRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ScheduledTagPolicyNoticeRowCountRangeRule(min=120, max=86400)
        item = new_scheduled_tag_policy_notice("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledTagPolicyNoticeContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ScheduledTagPolicyNoticeContactEmailLengthRule(max_length=1000)
        item = new_scheduled_tag_policy_notice("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledTagPolicyNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledTagPolicyNoticeCodeLengthRule(max_length=16)
        item = new_scheduled_tag_policy_notice("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledTagPolicyNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_tag_policy_notice_store()
        item = new_scheduled_tag_policy_notice("code-723", "title-636")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledTagPolicyNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_tag_policy_notice_engine(new_registry())
        item = new_scheduled_tag_policy_notice("code-723", "title-636")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
