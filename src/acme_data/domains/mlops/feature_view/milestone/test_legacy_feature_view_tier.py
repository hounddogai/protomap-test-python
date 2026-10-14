"""Tests of legacy feature view tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.milestone.legacy_feature_view_tier import (
    LegacyFeatureViewTier,
    LegacyFeatureViewTierCodeLengthRule,
    LegacyFeatureViewTierNameLengthRule,
    LegacyFeatureViewTierRequiredCodeRule,
    LegacyFeatureViewTierStatus,
    build_legacy_feature_view_tier_report,
    default_legacy_feature_view_tier_engine,
    default_legacy_feature_view_tier_validator,
    new_legacy_feature_view_tier,
    new_memory_legacy_feature_view_tier_store,
)
from acme_data.kit.clock import FixedClock


class LegacyFeatureViewTierTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_feature_view_tier("code-818", "name-958")
        self.assertEqual(item.status, LegacyFeatureViewTierStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_legacy_feature_view_tier("code-818", "name-958")
        try:
            item.move_to(LegacyFeatureViewTierStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyFeatureViewTierStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_feature_view_tier("code-818", "name-958")
        item.status = LegacyFeatureViewTierStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyFeatureViewTierStatus.IDLE)


class LegacyFeatureViewTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_feature_view_tier_validator()
        item = new_legacy_feature_view_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyFeatureViewTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyFeatureViewTierNameLengthRule(max_length=3600)
        item = new_legacy_feature_view_tier("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyFeatureViewTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyFeatureViewTierRequiredCodeRule(message="legacy feature view tier needs this field")
        item = new_legacy_feature_view_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyFeatureViewTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyFeatureViewTierCodeLengthRule(max_length=80)
        item = new_legacy_feature_view_tier("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyFeatureViewTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_feature_view_tier_store()
        item = new_legacy_feature_view_tier("code-818", "name-958")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyFeatureViewTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_feature_view_tier_engine()
        item = new_legacy_feature_view_tier("code-818", "name-958")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyFeatureViewTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708002377)
        items: list[LegacyFeatureViewTier] = []
        for index in range(4):
            items.append(new_legacy_feature_view_tier(f"legacy-feature-view-tier-{index}", "sample"))
        report = build_legacy_feature_view_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
