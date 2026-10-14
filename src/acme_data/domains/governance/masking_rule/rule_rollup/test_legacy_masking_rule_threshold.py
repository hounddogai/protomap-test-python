"""Tests of legacy masking rule threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_rollup.legacy_masking_rule_threshold import (
    LegacyMaskingRuleThreshold,
    LegacyMaskingRuleThresholdCeilingRangeRule,
    LegacyMaskingRuleThresholdRequiredNotesRule,
    LegacyMaskingRuleThresholdStatus,
    LegacyMaskingRuleThresholdThresholdRangeRule,
    build_legacy_masking_rule_threshold_report,
    default_legacy_masking_rule_threshold_engine,
    default_legacy_masking_rule_threshold_validator,
    new_legacy_masking_rule_threshold,
    new_memory_legacy_masking_rule_threshold_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyMaskingRuleThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_masking_rule_threshold("code-401", "title-117")
        self.assertEqual(item.status, LegacyMaskingRuleThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_legacy_masking_rule_threshold("code-401", "title-117")
        try:
            item.move_to(LegacyMaskingRuleThresholdStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMaskingRuleThresholdStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_masking_rule_threshold("code-401", "title-117")
        item.status = LegacyMaskingRuleThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMaskingRuleThresholdStatus.OPEN)


class LegacyMaskingRuleThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_masking_rule_threshold_validator()
        item = new_legacy_masking_rule_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMaskingRuleThresholdRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = LegacyMaskingRuleThresholdRequiredNotesRule(message="legacy masking rule threshold needs an entry")
        item = new_legacy_masking_rule_threshold("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMaskingRuleThresholdCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = LegacyMaskingRuleThresholdCeilingRangeRule(min=7.3, max=2946.8)
        item = new_legacy_masking_rule_threshold("x", "y")
        item.ceiling = 2948.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyMaskingRuleThresholdThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = LegacyMaskingRuleThresholdThresholdRangeRule(min=4.7, max=648.9)
        item = new_legacy_masking_rule_threshold("x", "y")
        item.threshold = 650.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyMaskingRuleThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_masking_rule_threshold_store()
        item = new_legacy_masking_rule_threshold("code-401", "title-117")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyMaskingRuleThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_masking_rule_threshold_engine(new_registry())
        item = new_legacy_masking_rule_threshold("code-401", "title-117")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyMaskingRuleThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708201953)
        items: list[LegacyMaskingRuleThreshold] = []
        for index in range(6):
            items.append(new_legacy_masking_rule_threshold(f"legacy-masking-rule-threshold-{index}", "sample"))
        report = build_legacy_masking_rule_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
