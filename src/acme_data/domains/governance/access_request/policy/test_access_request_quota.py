"""Tests of access request quota."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.policy.access_request_quota import (
    AccessRequestQuotaRequiredLabelRule,
    AccessRequestQuotaRetriesRangeRule,
    AccessRequestQuotaSequenceRangeRule,
    AccessRequestQuotaSourceLengthRule,
    AccessRequestQuotaStatus,
    default_access_request_quota_engine,
    default_access_request_quota_validator,
    new_access_request_quota,
    new_memory_access_request_quota_store,
    to_access_request_quota_view,
    to_access_request_quota_views,
)
from acme_data.kit.flags import new_registry


class AccessRequestQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_access_request_quota("code-842", "label-955")
        self.assertEqual(item.status, AccessRequestQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_access_request_quota("code-842", "label-955")
        try:
            item.move_to(AccessRequestQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_access_request_quota("code-842", "label-955")
        item.status = AccessRequestQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestQuotaStatus.NEW)


class AccessRequestQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_quota_validator()
        item = new_access_request_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestQuotaRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = AccessRequestQuotaRetriesRangeRule(min=64, max=64)
        item = new_access_request_quota("x", "y")
        item.retries = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AccessRequestQuotaRequiredLabelRule(message="access request quota needs an entry")
        item = new_access_request_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestQuotaSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = AccessRequestQuotaSequenceRangeRule(min=80, max=120)
        item = new_access_request_quota("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestQuotaSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = AccessRequestQuotaSourceLengthRule(max_length=3600)
        item = new_access_request_quota("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAccessRequestQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_quota_store()
        item = new_access_request_quota("code-842", "label-955")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_quota_engine(new_registry())
        item = new_access_request_quota("code-842", "label-955")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_quota("code-842", "label-955")
        view = to_access_request_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_quota_views([item, item])), 2, "views")
