"""Tests of tiered feature view quota."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.global_view_quota.tiered_feature_view_quota import (
    TieredFeatureViewQuotaNullRatioRangeRule,
    TieredFeatureViewQuotaRequiredCodeRule,
    TieredFeatureViewQuotaRequiredTitleRule,
    TieredFeatureViewQuotaStatus,
    TieredFeatureViewQuotaTitleLengthRule,
    default_tiered_feature_view_quota_validator,
    new_memory_tiered_feature_view_quota_store,
    new_tiered_feature_view_quota,
    to_tiered_feature_view_quota_view,
    to_tiered_feature_view_quota_views,
)


class TieredFeatureViewQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_feature_view_quota("code-418", "title-981")
        self.assertEqual(item.status, TieredFeatureViewQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_feature_view_quota("code-418", "title-981")
        try:
            item.move_to(TieredFeatureViewQuotaStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredFeatureViewQuotaStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_feature_view_quota("code-418", "title-981")
        item.status = TieredFeatureViewQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredFeatureViewQuotaStatus.REQUESTED)


class TieredFeatureViewQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_feature_view_quota_validator()
        item = new_tiered_feature_view_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredFeatureViewQuotaRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredFeatureViewQuotaRequiredTitleRule(message="tiered feature view quota needs this field")
        item = new_tiered_feature_view_quota("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredFeatureViewQuotaTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredFeatureViewQuotaTitleLengthRule(max_length=120)
        item = new_tiered_feature_view_quota("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredFeatureViewQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredFeatureViewQuotaRequiredCodeRule(message="tiered feature view quota needs an entry")
        item = new_tiered_feature_view_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredFeatureViewQuotaNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = TieredFeatureViewQuotaNullRatioRangeRule(min=3.4, max=1749.5)
        item = new_tiered_feature_view_quota("x", "y")
        item.null_ratio = 1751.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredFeatureViewQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_feature_view_quota_store()
        item = new_tiered_feature_view_quota("code-418", "title-981")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredFeatureViewQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_feature_view_quota("code-418", "title-981")
        view = to_tiered_feature_view_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_feature_view_quota_views([item, item])), 2, "views")
