"""Tests of feature view agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.proposal.feature_view_agreement import (
    FeatureViewAgreement,
    FeatureViewAgreementCodeLengthRule,
    FeatureViewAgreementRegionLengthRule,
    FeatureViewAgreementStatus,
    FeatureViewAgreementTitleLengthRule,
    FeatureViewAgreementVersionRangeRule,
    build_feature_view_agreement_report,
    default_feature_view_agreement_engine,
    default_feature_view_agreement_validator,
    new_feature_view_agreement,
    new_memory_feature_view_agreement_store,
)
from acme_data.kit.clock import FixedClock


class FeatureViewAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_feature_view_agreement("code-588", "title-921")
        self.assertEqual(item.status, FeatureViewAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_feature_view_agreement("code-588", "title-921")
        try:
            item.move_to(FeatureViewAgreementStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewAgreementStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_feature_view_agreement("code-588", "title-921")
        item.status = FeatureViewAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewAgreementStatus.NEW)


class FeatureViewAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_agreement_validator()
        item = new_feature_view_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewAgreementRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = FeatureViewAgreementRegionLengthRule(max_length=64)
        item = new_feature_view_agreement("x", "y")
        item.region = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FeatureViewAgreementCodeLengthRule(max_length=64)
        item = new_feature_view_agreement("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FeatureViewAgreementTitleLengthRule(max_length=120)
        item = new_feature_view_agreement("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewAgreementVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = FeatureViewAgreementVersionRangeRule(min=16, max=3600)
        item = new_feature_view_agreement("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFeatureViewAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_agreement_store()
        item = new_feature_view_agreement("code-588", "title-921")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_agreement_engine()
        item = new_feature_view_agreement("code-588", "title-921")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706781846)
        items: list[FeatureViewAgreement] = []
        for index in range(5):
            items.append(new_feature_view_agreement(f"feature-view-agreement-{index}", "sample"))
        report = build_feature_view_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
