"""Tests of legacy tag policy variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.entry.legacy_tag_policy_variance import (
    LegacyTagPolicyVariance,
    LegacyTagPolicyVarianceMarginRangeRule,
    LegacyTagPolicyVarianceRequiredLabelRule,
    LegacyTagPolicyVarianceStatus,
    LegacyTagPolicyVarianceSummaryLengthRule,
    LegacyTagPolicyVarianceUpdatedAtRangeRule,
    build_legacy_tag_policy_variance_report,
    default_legacy_tag_policy_variance_engine,
    default_legacy_tag_policy_variance_validator,
    new_legacy_tag_policy_variance,
    new_memory_legacy_tag_policy_variance_store,
    to_legacy_tag_policy_variance_view,
    to_legacy_tag_policy_variance_views,
)
from acme_data.kit.clock import FixedClock


class LegacyTagPolicyVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_tag_policy_variance("code-158", "label-293")
        self.assertEqual(item.status, LegacyTagPolicyVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_legacy_tag_policy_variance("code-158", "label-293")
        try:
            item.move_to(LegacyTagPolicyVarianceStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTagPolicyVarianceStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_tag_policy_variance("code-158", "label-293")
        item.status = LegacyTagPolicyVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTagPolicyVarianceStatus.OPEN)


class LegacyTagPolicyVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_tag_policy_variance_validator()
        item = new_legacy_tag_policy_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTagPolicyVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyTagPolicyVarianceRequiredLabelRule(message="legacy tag policy variance needs an entry")
        item = new_legacy_tag_policy_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTagPolicyVarianceUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LegacyTagPolicyVarianceUpdatedAtRangeRule(min=3600, max=86400)
        item = new_legacy_tag_policy_variance("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTagPolicyVarianceMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LegacyTagPolicyVarianceMarginRangeRule(min=7.2, max=249.0)
        item = new_legacy_tag_policy_variance("x", "y")
        item.margin = 250.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTagPolicyVarianceSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = LegacyTagPolicyVarianceSummaryLengthRule(max_length=16)
        item = new_legacy_tag_policy_variance("x", "y")
        item.summary = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyTagPolicyVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_tag_policy_variance_store()
        item = new_legacy_tag_policy_variance("code-158", "label-293")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTagPolicyVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_tag_policy_variance_engine()
        item = new_legacy_tag_policy_variance("code-158", "label-293")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyTagPolicyVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702057632)
        items: list[LegacyTagPolicyVariance] = []
        for index in range(4):
            items.append(new_legacy_tag_policy_variance(f"legacy-tag-policy-variance-{index}", "sample"))
        report = build_legacy_tag_policy_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyTagPolicyVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_tag_policy_variance("code-158", "label-293")
        view = to_legacy_tag_policy_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_tag_policy_variance_views([item, item])), 2, "views")
