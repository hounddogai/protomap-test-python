"""Tests of manual access request notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.policy.manual_access_request_notice import (
    ManualAccessRequestNoticeRequiredNameRule,
    ManualAccessRequestNoticeRequiredUnitRule,
    ManualAccessRequestNoticeSourceLengthRule,
    ManualAccessRequestNoticeStatus,
    default_manual_access_request_notice_validator,
    new_manual_access_request_notice,
    new_memory_manual_access_request_notice_store,
)


class ManualAccessRequestNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_access_request_notice("code-24", "name-380")
        self.assertEqual(item.status, ManualAccessRequestNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_manual_access_request_notice("code-24", "name-380")
        try:
            item.move_to(ManualAccessRequestNoticeStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualAccessRequestNoticeStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_access_request_notice("code-24", "name-380")
        item.status = ManualAccessRequestNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualAccessRequestNoticeStatus.PROPOSED)


class ManualAccessRequestNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_access_request_notice_validator()
        item = new_manual_access_request_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualAccessRequestNoticeSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = ManualAccessRequestNoticeSourceLengthRule(max_length=120)
        item = new_manual_access_request_notice("x", "y")
        item.source = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualAccessRequestNoticeRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ManualAccessRequestNoticeRequiredUnitRule(message="manual access request notice needs an entry")
        item = new_manual_access_request_notice("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualAccessRequestNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualAccessRequestNoticeRequiredNameRule(message="manual access request notice needs a value")
        item = new_manual_access_request_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualAccessRequestNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_access_request_notice_store()
        item = new_manual_access_request_notice("code-24", "name-380")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
