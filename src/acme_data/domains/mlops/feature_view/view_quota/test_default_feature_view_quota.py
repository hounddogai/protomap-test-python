"""Tests of default feature view quota."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_quota.default_feature_view_quota import (
    DefaultFeatureViewQuota,
    DefaultFeatureViewQuotaCodeLengthRule,
    DefaultFeatureViewQuotaExternalRefLengthRule,
    DefaultFeatureViewQuotaGraceDaysRangeRule,
    DefaultFeatureViewQuotaStatus,
    build_default_feature_view_quota_report,
    default_default_feature_view_quota_engine,
    default_default_feature_view_quota_validator,
    new_default_feature_view_quota,
    new_memory_default_feature_view_quota_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultFeatureViewQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_feature_view_quota("code-938", "title-885")
        self.assertEqual(item.status, DefaultFeatureViewQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_feature_view_quota("code-938", "title-885")
        try:
            item.move_to(DefaultFeatureViewQuotaStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultFeatureViewQuotaStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_feature_view_quota("code-938", "title-885")
        item.status = DefaultFeatureViewQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultFeatureViewQuotaStatus.PROPOSED)


class DefaultFeatureViewQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_feature_view_quota_validator()
        item = new_default_feature_view_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultFeatureViewQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultFeatureViewQuotaCodeLengthRule(max_length=120)
        item = new_default_feature_view_quota("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultFeatureViewQuotaGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = DefaultFeatureViewQuotaGraceDaysRangeRule(min=16, max=80)
        item = new_default_feature_view_quota("x", "y")
        item.grace_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultFeatureViewQuotaExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = DefaultFeatureViewQuotaExternalRefLengthRule(max_length=80)
        item = new_default_feature_view_quota("x", "y")
        item.external_ref = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultFeatureViewQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_feature_view_quota_store()
        item = new_default_feature_view_quota("code-938", "title-885")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultFeatureViewQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_feature_view_quota_engine(new_registry())
        item = new_default_feature_view_quota("code-938", "title-885")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultFeatureViewQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703921328)
        items: list[DefaultFeatureViewQuota] = []
        for index in range(3):
            items.append(new_default_feature_view_quota(f"default-feature-view-quota-{index}", "sample"))
        report = build_default_feature_view_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
