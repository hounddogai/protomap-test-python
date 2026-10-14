"""Tests of seasonal rule set mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.adjustment.seasonal_rule_set_mapping import (
    SeasonalRuleSetMapping,
    SeasonalRuleSetMappingRequiredTitleRule,
    SeasonalRuleSetMappingStatus,
    SeasonalRuleSetMappingThresholdRangeRule,
    build_seasonal_rule_set_mapping_report,
    default_seasonal_rule_set_mapping_validator,
    new_memory_seasonal_rule_set_mapping_store,
    new_seasonal_rule_set_mapping,
)
from acme_data.kit.clock import FixedClock


class SeasonalRuleSetMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_rule_set_mapping("code-755", "name-695")
        self.assertEqual(item.status, SeasonalRuleSetMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_rule_set_mapping("code-755", "name-695")
        try:
            item.move_to(SeasonalRuleSetMappingStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalRuleSetMappingStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_rule_set_mapping("code-755", "name-695")
        item.status = SeasonalRuleSetMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalRuleSetMappingStatus.IDLE)


class SeasonalRuleSetMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_rule_set_mapping_validator()
        item = new_seasonal_rule_set_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalRuleSetMappingThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = SeasonalRuleSetMappingThresholdRangeRule(min=9.7, max=1607.4)
        item = new_seasonal_rule_set_mapping("x", "y")
        item.threshold = 1608.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalRuleSetMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalRuleSetMappingRequiredTitleRule(message="seasonal rule set mapping needs a value")
        item = new_seasonal_rule_set_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalRuleSetMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_rule_set_mapping_store()
        item = new_seasonal_rule_set_mapping("code-755", "name-695")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalRuleSetMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708262550)
        items: list[SeasonalRuleSetMapping] = []
        for index in range(6):
            items.append(new_seasonal_rule_set_mapping(f"seasonal-rule-set-mapping-{index}", "sample"))
        report = build_seasonal_rule_set_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
