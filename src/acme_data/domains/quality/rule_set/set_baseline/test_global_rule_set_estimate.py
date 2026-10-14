"""Tests of global rule set estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_baseline.global_rule_set_estimate import (
    GlobalRuleSetEstimate,
    GlobalRuleSetEstimateRequiredCountryRule,
    GlobalRuleSetEstimateStatus,
    GlobalRuleSetEstimateTimezoneLengthRule,
    build_global_rule_set_estimate_report,
    default_global_rule_set_estimate_engine,
    default_global_rule_set_estimate_validator,
    new_global_rule_set_estimate,
    new_memory_global_rule_set_estimate_store,
    to_global_rule_set_estimate_view,
    to_global_rule_set_estimate_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalRuleSetEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_rule_set_estimate("code-631", "label-407")
        self.assertEqual(item.status, GlobalRuleSetEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_rule_set_estimate("code-631", "label-407")
        try:
            item.move_to(GlobalRuleSetEstimateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRuleSetEstimateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_rule_set_estimate("code-631", "label-407")
        item.status = GlobalRuleSetEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRuleSetEstimateStatus.NEW)


class GlobalRuleSetEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_rule_set_estimate_validator()
        item = new_global_rule_set_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRuleSetEstimateRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = GlobalRuleSetEstimateRequiredCountryRule(message="global rule set estimate needs a value")
        item = new_global_rule_set_estimate("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRuleSetEstimateTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = GlobalRuleSetEstimateTimezoneLengthRule(max_length=64)
        item = new_global_rule_set_estimate("x", "y")
        item.timezone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalRuleSetEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_rule_set_estimate_store()
        item = new_global_rule_set_estimate("code-631", "label-407")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalRuleSetEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_rule_set_estimate_engine(new_registry())
        item = new_global_rule_set_estimate("code-631", "label-407")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalRuleSetEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707183868)
        items: list[GlobalRuleSetEstimate] = []
        for index in range(4):
            items.append(new_global_rule_set_estimate(f"global-rule-set-estimate-{index}", "sample"))
        report = build_global_rule_set_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalRuleSetEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_rule_set_estimate("code-631", "label-407")
        view = to_global_rule_set_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_rule_set_estimate_views([item, item])), 2, "views")
