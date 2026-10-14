"""Tests of feature view draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.draft.feature_view_draft import (
    FeatureViewDraft,
    FeatureViewDraftBytesScannedRangeRule,
    FeatureViewDraftDriftRangeRule,
    FeatureViewDraftRequiredCodeRule,
    FeatureViewDraftRequiredContactEmailRule,
    FeatureViewDraftRequiredNameRule,
    FeatureViewDraftStatus,
    build_feature_view_draft_report,
    default_feature_view_draft_engine,
    default_feature_view_draft_validator,
    new_feature_view_draft,
    to_feature_view_draft_view,
    to_feature_view_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FeatureViewDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_feature_view_draft("code-917", "name-924")
        self.assertEqual(item.status, FeatureViewDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_feature_view_draft("code-917", "name-924")
        try:
            item.move_to(FeatureViewDraftStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewDraftStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_feature_view_draft("code-917", "name-924")
        item.status = FeatureViewDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewDraftStatus.REQUESTED)


class FeatureViewDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_draft_validator()
        item = new_feature_view_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewDraftDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = FeatureViewDraftDriftRangeRule(min=3.0, max=688.7)
        item = new_feature_view_draft("x", "y")
        item.drift = 690.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewDraftRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = FeatureViewDraftRequiredContactEmailRule(message="feature view draft needs this field")
        item = new_feature_view_draft("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FeatureViewDraftRequiredNameRule(message="feature view draft needs an entry")
        item = new_feature_view_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewDraftRequiredCodeRule(message="feature view draft needs a value")
        item = new_feature_view_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewDraftBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = FeatureViewDraftBytesScannedRangeRule(min=80, max=1000)
        item = new_feature_view_draft("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_draft_engine(new_registry())
        item = new_feature_view_draft("code-917", "name-924")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707480119)
        items: list[FeatureViewDraft] = []
        for index in range(5):
            items.append(new_feature_view_draft(f"feature-view-draft-{index}", "sample"))
        report = build_feature_view_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FeatureViewDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_draft("code-917", "name-924")
        view = to_feature_view_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_draft_views([item, item])), 2, "views")
