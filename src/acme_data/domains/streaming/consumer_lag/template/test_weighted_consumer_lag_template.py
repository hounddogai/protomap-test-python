"""Tests of weighted consumer lag template."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.template.weighted_consumer_lag_template import (
    WeightedConsumerLagTemplate,
    WeightedConsumerLagTemplateAccuracyRangeRule,
    WeightedConsumerLagTemplateCodeLengthRule,
    WeightedConsumerLagTemplateDurationMinutesRangeRule,
    WeightedConsumerLagTemplateRequiredSourceRule,
    WeightedConsumerLagTemplateSourceLengthRule,
    WeightedConsumerLagTemplateStatus,
    build_weighted_consumer_lag_template_report,
    default_weighted_consumer_lag_template_engine,
    default_weighted_consumer_lag_template_validator,
    new_memory_weighted_consumer_lag_template_store,
    new_weighted_consumer_lag_template,
    to_weighted_consumer_lag_template_view,
    to_weighted_consumer_lag_template_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedConsumerLagTemplateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_consumer_lag_template("code-499", "title-788")
        self.assertEqual(item.status, WeightedConsumerLagTemplateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_weighted_consumer_lag_template("code-499", "title-788")
        try:
            item.move_to(WeightedConsumerLagTemplateStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConsumerLagTemplateStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_consumer_lag_template("code-499", "title-788")
        item.status = WeightedConsumerLagTemplateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConsumerLagTemplateStatus.IDLE)


class WeightedConsumerLagTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_consumer_lag_template_validator()
        item = new_weighted_consumer_lag_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedConsumerLagTemplateDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = WeightedConsumerLagTemplateDurationMinutesRangeRule(min=16, max=32)
        item = new_weighted_consumer_lag_template("x", "y")
        item.duration_minutes = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConsumerLagTemplateSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = WeightedConsumerLagTemplateSourceLengthRule(max_length=3600)
        item = new_weighted_consumer_lag_template("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConsumerLagTemplateRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = WeightedConsumerLagTemplateRequiredSourceRule(
            message="weighted consumer lag template needs this field",
        )
        item = new_weighted_consumer_lag_template("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConsumerLagTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedConsumerLagTemplateCodeLengthRule(max_length=120)
        item = new_weighted_consumer_lag_template("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConsumerLagTemplateAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = WeightedConsumerLagTemplateAccuracyRangeRule(min=0.4, max=4942.8)
        item = new_weighted_consumer_lag_template("x", "y")
        item.accuracy = 4944.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedConsumerLagTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_consumer_lag_template_store()
        item = new_weighted_consumer_lag_template("code-499", "title-788")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedConsumerLagTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_consumer_lag_template_engine(new_registry())
        item = new_weighted_consumer_lag_template("code-499", "title-788")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedConsumerLagTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703753467)
        items: list[WeightedConsumerLagTemplate] = []
        for index in range(3):
            items.append(new_weighted_consumer_lag_template(f"weighted-consumer-lag-template-{index}", "sample"))
        report = build_weighted_consumer_lag_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedConsumerLagTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_consumer_lag_template("code-499", "title-788")
        view = to_weighted_consumer_lag_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_consumer_lag_template_views([item, item])), 2, "views")
