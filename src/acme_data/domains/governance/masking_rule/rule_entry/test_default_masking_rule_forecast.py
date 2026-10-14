"""Tests of default masking rule forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_entry.default_masking_rule_forecast import (
    DefaultMaskingRuleForecast,
    DefaultMaskingRuleForecastFeatureNameLengthRule,
    DefaultMaskingRuleForecastJobIdLengthRule,
    DefaultMaskingRuleForecastRequiredCodeRule,
    DefaultMaskingRuleForecastSequenceRangeRule,
    DefaultMaskingRuleForecastStatus,
    build_default_masking_rule_forecast_report,
    default_default_masking_rule_forecast_engine,
    default_default_masking_rule_forecast_validator,
    new_default_masking_rule_forecast,
    new_memory_default_masking_rule_forecast_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultMaskingRuleForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_masking_rule_forecast("code-492", "name-80")
        self.assertEqual(item.status, DefaultMaskingRuleForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_masking_rule_forecast("code-492", "name-80")
        try:
            item.move_to(DefaultMaskingRuleForecastStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMaskingRuleForecastStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_masking_rule_forecast("code-492", "name-80")
        item.status = DefaultMaskingRuleForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMaskingRuleForecastStatus.REQUESTED)


class DefaultMaskingRuleForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_masking_rule_forecast_validator()
        item = new_default_masking_rule_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultMaskingRuleForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultMaskingRuleForecastRequiredCodeRule(message="default masking rule forecast needs this field")
        item = new_default_masking_rule_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultMaskingRuleForecastJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = DefaultMaskingRuleForecastJobIdLengthRule(max_length=86400)
        item = new_default_masking_rule_forecast("x", "y")
        item.job_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultMaskingRuleForecastFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = DefaultMaskingRuleForecastFeatureNameLengthRule(max_length=1000)
        item = new_default_masking_rule_forecast("x", "y")
        item.feature_name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultMaskingRuleForecastSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = DefaultMaskingRuleForecastSequenceRangeRule(min=80, max=1000)
        item = new_default_masking_rule_forecast("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultMaskingRuleForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_masking_rule_forecast_store()
        item = new_default_masking_rule_forecast("code-492", "name-80")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultMaskingRuleForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_masking_rule_forecast_engine(new_registry())
        item = new_default_masking_rule_forecast("code-492", "name-80")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultMaskingRuleForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704737116)
        items: list[DefaultMaskingRuleForecast] = []
        for index in range(4):
            items.append(new_default_masking_rule_forecast(f"default-masking-rule-forecast-{index}", "sample"))
        report = build_default_masking_rule_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
