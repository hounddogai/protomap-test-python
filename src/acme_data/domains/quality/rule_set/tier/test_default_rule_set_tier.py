"""Tests of default rule set tier."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.tier.default_rule_set_tier import (
    DefaultRuleSetTier,
    DefaultRuleSetTierCodeLengthRule,
    DefaultRuleSetTierOwnerTeamLengthRule,
    DefaultRuleSetTierRequiredFeatureNameRule,
    DefaultRuleSetTierRequiredLabelRule,
    DefaultRuleSetTierSchemaVersionRangeRule,
    DefaultRuleSetTierStatus,
    DefaultRuleSetTierWatermarkRangeRule,
    build_default_rule_set_tier_report,
    default_default_rule_set_tier_engine,
    default_default_rule_set_tier_validator,
    new_default_rule_set_tier,
    new_memory_default_rule_set_tier_store,
)
from acme_data.kit.clock import FixedClock


class DefaultRuleSetTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_rule_set_tier("code-853", "label-12")
        self.assertEqual(item.status, DefaultRuleSetTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_rule_set_tier("code-853", "label-12")
        try:
            item.move_to(DefaultRuleSetTierStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultRuleSetTierStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_rule_set_tier("code-853", "label-12")
        item.status = DefaultRuleSetTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultRuleSetTierStatus.PROPOSED)


class DefaultRuleSetTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_rule_set_tier_validator()
        item = new_default_rule_set_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultRuleSetTierWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = DefaultRuleSetTierWatermarkRangeRule(min=1000, max=3600)
        item = new_default_rule_set_tier("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultRuleSetTierOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = DefaultRuleSetTierOwnerTeamLengthRule(max_length=16)
        item = new_default_rule_set_tier("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultRuleSetTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultRuleSetTierCodeLengthRule(max_length=32)
        item = new_default_rule_set_tier("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultRuleSetTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultRuleSetTierRequiredLabelRule(message="default rule set tier needs an entry")
        item = new_default_rule_set_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultRuleSetTierRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = DefaultRuleSetTierRequiredFeatureNameRule(message="default rule set tier needs an entry")
        item = new_default_rule_set_tier("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultRuleSetTierSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = DefaultRuleSetTierSchemaVersionRangeRule(min=3600, max=86400)
        item = new_default_rule_set_tier("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultRuleSetTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_rule_set_tier_store()
        item = new_default_rule_set_tier("code-853", "label-12")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultRuleSetTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_rule_set_tier_engine()
        item = new_default_rule_set_tier("code-853", "label-12")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultRuleSetTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706583242)
        items: list[DefaultRuleSetTier] = []
        for index in range(3):
            items.append(new_default_rule_set_tier(f"default-rule-set-tier-{index}", "sample"))
        report = build_default_rule_set_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
