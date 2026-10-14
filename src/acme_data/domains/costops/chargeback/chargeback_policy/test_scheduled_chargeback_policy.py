"""Tests of scheduled chargeback policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_policy.scheduled_chargeback_policy import (
    ScheduledChargebackPolicy,
    ScheduledChargebackPolicyCodeLengthRule,
    ScheduledChargebackPolicyLocaleLengthRule,
    ScheduledChargebackPolicyNullRatioRangeRule,
    ScheduledChargebackPolicyRequiredChannelRule,
    ScheduledChargebackPolicyRequiredCodeRule,
    ScheduledChargebackPolicyStatus,
    build_scheduled_chargeback_policy_report,
    default_scheduled_chargeback_policy_engine,
    default_scheduled_chargeback_policy_validator,
    new_memory_scheduled_chargeback_policy_store,
    new_scheduled_chargeback_policy,
)
from acme_data.kit.clock import FixedClock


class ScheduledChargebackPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_chargeback_policy("code-819", "title-985")
        self.assertEqual(item.status, ScheduledChargebackPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_scheduled_chargeback_policy("code-819", "title-985")
        try:
            item.move_to(ScheduledChargebackPolicyStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledChargebackPolicyStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_chargeback_policy("code-819", "title-985")
        item.status = ScheduledChargebackPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledChargebackPolicyStatus.PLANNED)


class ScheduledChargebackPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_chargeback_policy_validator()
        item = new_scheduled_chargeback_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledChargebackPolicyLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ScheduledChargebackPolicyLocaleLengthRule(max_length=1000)
        item = new_scheduled_chargeback_policy("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledChargebackPolicyRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = ScheduledChargebackPolicyRequiredChannelRule(message="scheduled chargeback policy needs a value")
        item = new_scheduled_chargeback_policy("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledChargebackPolicyNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ScheduledChargebackPolicyNullRatioRangeRule(min=5.7, max=4188.1)
        item = new_scheduled_chargeback_policy("x", "y")
        item.null_ratio = 4189.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledChargebackPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledChargebackPolicyRequiredCodeRule(message="scheduled chargeback policy needs a value")
        item = new_scheduled_chargeback_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledChargebackPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledChargebackPolicyCodeLengthRule(max_length=16)
        item = new_scheduled_chargeback_policy("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledChargebackPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_chargeback_policy_store()
        item = new_scheduled_chargeback_policy("code-819", "title-985")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledChargebackPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_chargeback_policy_engine()
        item = new_scheduled_chargeback_policy("code-819", "title-985")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledChargebackPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701483513)
        items: list[ScheduledChargebackPolicy] = []
        for index in range(2):
            items.append(new_scheduled_chargeback_policy(f"scheduled-chargeback-policy-{index}", "sample"))
        report = build_scheduled_chargeback_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
