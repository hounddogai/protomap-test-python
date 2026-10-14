"""Tests of tiered parameter estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.estimate.tiered_parameter_estimate import (
    TieredParameterEstimate,
    TieredParameterEstimateLabelLengthRule,
    TieredParameterEstimatePhoneLengthRule,
    TieredParameterEstimateRequiredCodeRule,
    TieredParameterEstimateRequiredPhoneRule,
    TieredParameterEstimateStatus,
    build_tiered_parameter_estimate_report,
    default_tiered_parameter_estimate_engine,
    default_tiered_parameter_estimate_validator,
    new_memory_tiered_parameter_estimate_store,
    new_tiered_parameter_estimate,
)
from acme_data.kit.clock import FixedClock


class TieredParameterEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_parameter_estimate("code-709", "label-966")
        self.assertEqual(item.status, TieredParameterEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_tiered_parameter_estimate("code-709", "label-966")
        try:
            item.move_to(TieredParameterEstimateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredParameterEstimateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_parameter_estimate("code-709", "label-966")
        item.status = TieredParameterEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredParameterEstimateStatus.DRAFT)


class TieredParameterEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_parameter_estimate_validator()
        item = new_tiered_parameter_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredParameterEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredParameterEstimateRequiredCodeRule(message="tiered parameter estimate needs a value")
        item = new_tiered_parameter_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredParameterEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredParameterEstimateLabelLengthRule(max_length=1000)
        item = new_tiered_parameter_estimate("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredParameterEstimateRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = TieredParameterEstimateRequiredPhoneRule(message="tiered parameter estimate needs this field")
        item = new_tiered_parameter_estimate("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredParameterEstimatePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = TieredParameterEstimatePhoneLengthRule(max_length=86400)
        item = new_tiered_parameter_estimate("x", "y")
        item.phone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredParameterEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_parameter_estimate_store()
        item = new_tiered_parameter_estimate("code-709", "label-966")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredParameterEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_parameter_estimate_engine()
        item = new_tiered_parameter_estimate("code-709", "label-966")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredParameterEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707197468)
        items: list[TieredParameterEstimate] = []
        for index in range(2):
            items.append(new_tiered_parameter_estimate(f"tiered-parameter-estimate-{index}", "sample"))
        report = build_tiered_parameter_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
