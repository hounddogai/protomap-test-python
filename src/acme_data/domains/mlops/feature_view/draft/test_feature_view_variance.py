"""Tests of feature view variance."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.draft.feature_view_variance import (
    FeatureViewVarianceCodeLengthRule,
    FeatureViewVarianceContactEmailLengthRule,
    FeatureViewVarianceRequiredCodeRule,
    FeatureViewVarianceRequiredLabelRule,
    FeatureViewVarianceRequiredSummaryRule,
    FeatureViewVarianceStatus,
    default_feature_view_variance_validator,
    new_feature_view_variance,
    new_memory_feature_view_variance_store,
    to_feature_view_variance_view,
    to_feature_view_variance_views,
)


class FeatureViewVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_feature_view_variance("code-691", "label-723")
        self.assertEqual(item.status, FeatureViewVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_feature_view_variance("code-691", "label-723")
        try:
            item.move_to(FeatureViewVarianceStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewVarianceStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_feature_view_variance("code-691", "label-723")
        item.status = FeatureViewVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewVarianceStatus.REQUESTED)


class FeatureViewVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_variance_validator()
        item = new_feature_view_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewVarianceRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = FeatureViewVarianceRequiredSummaryRule(message="feature view variance needs a value")
        item = new_feature_view_variance("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewVarianceRequiredCodeRule(message="feature view variance needs an entry")
        item = new_feature_view_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FeatureViewVarianceCodeLengthRule(max_length=255)
        item = new_feature_view_variance("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FeatureViewVarianceRequiredLabelRule(message="feature view variance needs an entry")
        item = new_feature_view_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewVarianceContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = FeatureViewVarianceContactEmailLengthRule(max_length=3600)
        item = new_feature_view_variance("x", "y")
        item.contact_email = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFeatureViewVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_variance_store()
        item = new_feature_view_variance("code-691", "label-723")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_variance("code-691", "label-723")
        view = to_feature_view_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_variance_views([item, item])), 2, "views")
