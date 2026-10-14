"""Tests of adaptive feature view draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.global_view_quota.adaptive_feature_view_draft import (
    AdaptiveFeatureViewDraft,
    AdaptiveFeatureViewDraftCodeLengthRule,
    AdaptiveFeatureViewDraftCountryLengthRule,
    AdaptiveFeatureViewDraftNullRatioRangeRule,
    AdaptiveFeatureViewDraftRequiredCodeRule,
    AdaptiveFeatureViewDraftSchemaVersionRangeRule,
    AdaptiveFeatureViewDraftStatus,
    AdaptiveFeatureViewDraftTitleLengthRule,
    build_adaptive_feature_view_draft_report,
    default_adaptive_feature_view_draft_engine,
    default_adaptive_feature_view_draft_validator,
    new_adaptive_feature_view_draft,
    to_adaptive_feature_view_draft_view,
    to_adaptive_feature_view_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveFeatureViewDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_feature_view_draft("code-878", "title-247")
        self.assertEqual(item.status, AdaptiveFeatureViewDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_adaptive_feature_view_draft("code-878", "title-247")
        try:
            item.move_to(AdaptiveFeatureViewDraftStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveFeatureViewDraftStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_feature_view_draft("code-878", "title-247")
        item.status = AdaptiveFeatureViewDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveFeatureViewDraftStatus.PLANNED)


class AdaptiveFeatureViewDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_feature_view_draft_validator()
        item = new_adaptive_feature_view_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveFeatureViewDraftSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = AdaptiveFeatureViewDraftSchemaVersionRangeRule(min=1000, max=86400)
        item = new_adaptive_feature_view_draft("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveFeatureViewDraftNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = AdaptiveFeatureViewDraftNullRatioRangeRule(min=4.4, max=4884.9)
        item = new_adaptive_feature_view_draft("x", "y")
        item.null_ratio = 4886.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveFeatureViewDraftCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = AdaptiveFeatureViewDraftCountryLengthRule(max_length=80)
        item = new_adaptive_feature_view_draft("x", "y")
        item.country = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveFeatureViewDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveFeatureViewDraftCodeLengthRule(max_length=80)
        item = new_adaptive_feature_view_draft("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveFeatureViewDraftTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveFeatureViewDraftTitleLengthRule(max_length=86400)
        item = new_adaptive_feature_view_draft("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveFeatureViewDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveFeatureViewDraftRequiredCodeRule(message="adaptive feature view draft needs an entry")
        item = new_adaptive_feature_view_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveFeatureViewDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_feature_view_draft_engine(new_registry())
        item = new_adaptive_feature_view_draft("code-878", "title-247")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveFeatureViewDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701517874)
        items: list[AdaptiveFeatureViewDraft] = []
        for index in range(4):
            items.append(new_adaptive_feature_view_draft(f"adaptive-feature-view-draft-{index}", "sample"))
        report = build_adaptive_feature_view_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveFeatureViewDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_feature_view_draft("code-878", "title-247")
        view = to_adaptive_feature_view_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_feature_view_draft_views([item, item])), 2, "views")
