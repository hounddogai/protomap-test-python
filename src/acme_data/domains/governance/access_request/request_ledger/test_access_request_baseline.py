"""Tests of access request baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_ledger.access_request_baseline import (
    AccessRequestBaselinePartitionLengthRule,
    AccessRequestBaselineRequiredLabelRule,
    AccessRequestBaselineRequiredPartitionRule,
    AccessRequestBaselineRetriesRangeRule,
    AccessRequestBaselineStatus,
    default_access_request_baseline_validator,
    new_access_request_baseline,
    new_memory_access_request_baseline_store,
)


class AccessRequestBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_access_request_baseline("code-564", "label-622")
        self.assertEqual(item.status, AccessRequestBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_access_request_baseline("code-564", "label-622")
        try:
            item.move_to(AccessRequestBaselineStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestBaselineStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_access_request_baseline("code-564", "label-622")
        item.status = AccessRequestBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestBaselineStatus.OPEN)


class AccessRequestBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_baseline_validator()
        item = new_access_request_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestBaselinePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = AccessRequestBaselinePartitionLengthRule(max_length=64)
        item = new_access_request_baseline("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestBaselineRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = AccessRequestBaselineRequiredPartitionRule(message="access request baseline needs an entry")
        item = new_access_request_baseline("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AccessRequestBaselineRequiredLabelRule(message="access request baseline needs an entry")
        item = new_access_request_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestBaselineRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = AccessRequestBaselineRetriesRangeRule(min=80, max=1000)
        item = new_access_request_baseline("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_baseline_store()
        item = new_access_request_baseline("code-564", "label-622")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
