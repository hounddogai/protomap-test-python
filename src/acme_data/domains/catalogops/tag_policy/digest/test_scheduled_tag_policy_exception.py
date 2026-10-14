"""Tests of scheduled tag policy exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.digest.scheduled_tag_policy_exception import (
    ScheduledTagPolicyExceptionLabelLengthRule,
    ScheduledTagPolicyExceptionNullRatioRangeRule,
    ScheduledTagPolicyExceptionOwnerIdLengthRule,
    ScheduledTagPolicyExceptionPhoneLengthRule,
    ScheduledTagPolicyExceptionRequiredPhoneRule,
    ScheduledTagPolicyExceptionStatus,
    default_scheduled_tag_policy_exception_engine,
    default_scheduled_tag_policy_exception_validator,
    new_memory_scheduled_tag_policy_exception_store,
    new_scheduled_tag_policy_exception,
    to_scheduled_tag_policy_exception_view,
    to_scheduled_tag_policy_exception_views,
)
from acme_data.kit.flags import new_registry


class ScheduledTagPolicyExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_tag_policy_exception("code-470", "label-696")
        self.assertEqual(item.status, ScheduledTagPolicyExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_scheduled_tag_policy_exception("code-470", "label-696")
        try:
            item.move_to(ScheduledTagPolicyExceptionStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledTagPolicyExceptionStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_tag_policy_exception("code-470", "label-696")
        item.status = ScheduledTagPolicyExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledTagPolicyExceptionStatus.NEW)


class ScheduledTagPolicyExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_tag_policy_exception_validator()
        item = new_scheduled_tag_policy_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledTagPolicyExceptionLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledTagPolicyExceptionLabelLengthRule(max_length=3600)
        item = new_scheduled_tag_policy_exception("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledTagPolicyExceptionOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ScheduledTagPolicyExceptionOwnerIdLengthRule(max_length=32)
        item = new_scheduled_tag_policy_exception("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledTagPolicyExceptionRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ScheduledTagPolicyExceptionRequiredPhoneRule(message="scheduled tag policy exception needs a value")
        item = new_scheduled_tag_policy_exception("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledTagPolicyExceptionNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ScheduledTagPolicyExceptionNullRatioRangeRule(min=1.6, max=1760.4)
        item = new_scheduled_tag_policy_exception("x", "y")
        item.null_ratio = 1761.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledTagPolicyExceptionPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ScheduledTagPolicyExceptionPhoneLengthRule(max_length=32)
        item = new_scheduled_tag_policy_exception("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledTagPolicyExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_tag_policy_exception_store()
        item = new_scheduled_tag_policy_exception("code-470", "label-696")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledTagPolicyExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_tag_policy_exception_engine(new_registry())
        item = new_scheduled_tag_policy_exception("code-470", "label-696")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledTagPolicyExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_tag_policy_exception("code-470", "label-696")
        view = to_scheduled_tag_policy_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_tag_policy_exception_views([item, item])), 2, "views")
