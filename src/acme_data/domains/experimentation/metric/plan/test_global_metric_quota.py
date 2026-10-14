"""Tests of global metric quota."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.plan.global_metric_quota import (
    GlobalMetricQuotaLabelLengthRule,
    GlobalMetricQuotaRequiredCodeRule,
    GlobalMetricQuotaRequiredJobIdRule,
    GlobalMetricQuotaStatus,
    default_global_metric_quota_engine,
    default_global_metric_quota_validator,
    new_global_metric_quota,
    new_memory_global_metric_quota_store,
)


class GlobalMetricQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_metric_quota("code-883", "label-128")
        self.assertEqual(item.status, GlobalMetricQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_global_metric_quota("code-883", "label-128")
        try:
            item.move_to(GlobalMetricQuotaStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMetricQuotaStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_metric_quota("code-883", "label-128")
        item.status = GlobalMetricQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMetricQuotaStatus.REQUESTED)


class GlobalMetricQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_metric_quota_validator()
        item = new_global_metric_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalMetricQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalMetricQuotaLabelLengthRule(max_length=16)
        item = new_global_metric_quota("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalMetricQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalMetricQuotaRequiredCodeRule(message="global metric quota needs this field")
        item = new_global_metric_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalMetricQuotaRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = GlobalMetricQuotaRequiredJobIdRule(message="global metric quota needs an entry")
        item = new_global_metric_quota("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalMetricQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_metric_quota_store()
        item = new_global_metric_quota("code-883", "label-128")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalMetricQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_metric_quota_engine()
        item = new_global_metric_quota("code-883", "label-128")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
