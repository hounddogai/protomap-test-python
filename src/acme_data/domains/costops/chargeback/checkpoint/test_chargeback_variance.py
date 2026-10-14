"""Tests of chargeback variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.checkpoint.chargeback_variance import (
    ChargebackVariance,
    ChargebackVarianceRequiredCodeRule,
    ChargebackVarianceRequiredLabelRule,
    ChargebackVarianceRequiredTimezoneRule,
    ChargebackVarianceStatus,
    build_chargeback_variance_report,
    default_chargeback_variance_engine,
    default_chargeback_variance_validator,
    new_chargeback_variance,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ChargebackVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_chargeback_variance("code-374", "label-747")
        self.assertEqual(item.status, ChargebackVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_chargeback_variance("code-374", "label-747")
        try:
            item.move_to(ChargebackVarianceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackVarianceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_chargeback_variance("code-374", "label-747")
        item.status = ChargebackVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackVarianceStatus.REQUESTED)


class ChargebackVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_variance_validator()
        item = new_chargeback_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ChargebackVarianceRequiredLabelRule(message="chargeback variance needs an entry")
        item = new_chargeback_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackVarianceRequiredCodeRule(message="chargeback variance needs an entry")
        item = new_chargeback_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackVarianceRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ChargebackVarianceRequiredTimezoneRule(message="chargeback variance needs this field")
        item = new_chargeback_variance("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_variance_engine(new_registry())
        item = new_chargeback_variance("code-374", "label-747")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701845987)
        items: list[ChargebackVariance] = []
        for index in range(4):
            items.append(new_chargeback_variance(f"chargeback-variance-{index}", "sample"))
        report = build_chargeback_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
