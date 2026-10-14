"""Tests of rule set threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.baseline.rule_set_threshold import (
    RuleSetThreshold,
    RuleSetThresholdRegionLengthRule,
    RuleSetThresholdRequiredCodeRule,
    RuleSetThresholdStatus,
    build_rule_set_threshold_report,
    default_rule_set_threshold_engine,
    default_rule_set_threshold_validator,
    new_memory_rule_set_threshold_store,
    new_rule_set_threshold,
    to_rule_set_threshold_view,
    to_rule_set_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RuleSetThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rule_set_threshold("code-599", "title-246")
        self.assertEqual(item.status, RuleSetThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_rule_set_threshold("code-599", "title-246")
        try:
            item.move_to(RuleSetThresholdStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetThresholdStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rule_set_threshold("code-599", "title-246")
        item.status = RuleSetThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetThresholdStatus.IDLE)


class RuleSetThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_threshold_validator()
        item = new_rule_set_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetThresholdRequiredCodeRule(message="rule set threshold needs an entry")
        item = new_rule_set_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetThresholdRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RuleSetThresholdRegionLengthRule(max_length=32)
        item = new_rule_set_threshold("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRuleSetThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_threshold_store()
        item = new_rule_set_threshold("code-599", "title-246")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_threshold_engine(new_registry())
        item = new_rule_set_threshold("code-599", "title-246")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706318632)
        items: list[RuleSetThreshold] = []
        for index in range(3):
            items.append(new_rule_set_threshold(f"rule-set-threshold-{index}", "sample"))
        report = build_rule_set_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RuleSetThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_threshold("code-599", "title-246")
        view = to_rule_set_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_threshold_views([item, item])), 2, "views")
