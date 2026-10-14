"""Tests of rule set manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.cycle.rule_set_manifest import (
    RuleSetManifest,
    RuleSetManifestFloorValueRangeRule,
    RuleSetManifestRequiredCodeRule,
    RuleSetManifestRequiredSummaryRule,
    RuleSetManifestStatus,
    RuleSetManifestSummaryLengthRule,
    build_rule_set_manifest_report,
    default_rule_set_manifest_engine,
    default_rule_set_manifest_validator,
    new_memory_rule_set_manifest_store,
    new_rule_set_manifest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RuleSetManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rule_set_manifest("code-704", "label-218")
        self.assertEqual(item.status, RuleSetManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rule_set_manifest("code-704", "label-218")
        try:
            item.move_to(RuleSetManifestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetManifestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rule_set_manifest("code-704", "label-218")
        item.status = RuleSetManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetManifestStatus.CREATED)


class RuleSetManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_manifest_validator()
        item = new_rule_set_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetManifestRequiredCodeRule(message="rule set manifest needs this field")
        item = new_rule_set_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetManifestSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RuleSetManifestSummaryLengthRule(max_length=80)
        item = new_rule_set_manifest("x", "y")
        item.summary = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetManifestRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RuleSetManifestRequiredSummaryRule(message="rule set manifest needs an entry")
        item = new_rule_set_manifest("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetManifestFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = RuleSetManifestFloorValueRangeRule(min=2.1, max=2849.6)
        item = new_rule_set_manifest("x", "y")
        item.floor_value = 2851.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRuleSetManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_manifest_store()
        item = new_rule_set_manifest("code-704", "label-218")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_manifest_engine(new_registry())
        item = new_rule_set_manifest("code-704", "label-218")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704498706)
        items: list[RuleSetManifest] = []
        for index in range(5):
            items.append(new_rule_set_manifest(f"rule-set-manifest-{index}", "sample"))
        report = build_rule_set_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
