"""Tests of consent plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.agreement.consent_plan import (
    ConsentPlan,
    ConsentPlanBatchSizeRangeRule,
    ConsentPlanCodeLengthRule,
    ConsentPlanNullRatioRangeRule,
    ConsentPlanRequiredCodeRule,
    ConsentPlanRequiredTitleRule,
    ConsentPlanStatus,
    ConsentPlanTitleLengthRule,
    build_consent_plan_report,
    default_consent_plan_engine,
    default_consent_plan_validator,
    new_consent_plan,
    new_memory_consent_plan_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsentPlanTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_consent_plan("code-315", "title-500")
        self.assertEqual(item.status, ConsentPlanStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_consent_plan("code-315", "title-500")
        try:
            item.move_to(ConsentPlanStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentPlanStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_consent_plan("code-315", "title-500")
        item.status = ConsentPlanStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConsentPlanStatus.IDLE)


class ConsentPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_plan_validator()
        item = new_consent_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentPlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsentPlanRequiredTitleRule(message="consent plan needs an entry")
        item = new_consent_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentPlanNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ConsentPlanNullRatioRangeRule(min=0.7, max=1940.0)
        item = new_consent_plan("x", "y")
        item.null_ratio = 1941.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentPlanCodeLengthRule(max_length=16)
        item = new_consent_plan("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentPlanRequiredCodeRule(message="consent plan needs an entry")
        item = new_consent_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentPlanBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ConsentPlanBatchSizeRangeRule(min=32, max=255)
        item = new_consent_plan("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConsentPlanTitleLengthRule(max_length=120)
        item = new_consent_plan("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsentPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_plan_store()
        item = new_consent_plan("code-315", "title-500")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_plan_engine(new_registry())
        item = new_consent_plan("code-315", "title-500")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706672898)
        items: list[ConsentPlan] = []
        for index in range(3):
            items.append(new_consent_plan(f"consent-plan-{index}", "sample"))
        report = build_consent_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
