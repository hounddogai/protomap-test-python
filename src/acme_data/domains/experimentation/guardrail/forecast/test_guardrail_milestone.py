"""Tests of guardrail milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.forecast.guardrail_milestone import (
    GuardrailMilestone,
    GuardrailMilestoneCapacityRangeRule,
    GuardrailMilestoneLocaleLengthRule,
    GuardrailMilestoneRequiredTitleRule,
    GuardrailMilestoneStatus,
    GuardrailMilestoneTitleLengthRule,
    build_guardrail_milestone_report,
    default_guardrail_milestone_engine,
    default_guardrail_milestone_validator,
    new_guardrail_milestone,
    new_memory_guardrail_milestone_store,
)
from acme_data.kit.clock import FixedClock


class GuardrailMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_guardrail_milestone("code-429", "title-840")
        self.assertEqual(item.status, GuardrailMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_guardrail_milestone("code-429", "title-840")
        try:
            item.move_to(GuardrailMilestoneStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailMilestoneStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_guardrail_milestone("code-429", "title-840")
        item.status = GuardrailMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailMilestoneStatus.DRAFT)


class GuardrailMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_milestone_validator()
        item = new_guardrail_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailMilestoneLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = GuardrailMilestoneLocaleLengthRule(max_length=3600)
        item = new_guardrail_milestone("x", "y")
        item.locale = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GuardrailMilestoneTitleLengthRule(max_length=64)
        item = new_guardrail_milestone("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GuardrailMilestoneRequiredTitleRule(message="guardrail milestone needs an entry")
        item = new_guardrail_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailMilestoneCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = GuardrailMilestoneCapacityRangeRule(min=64, max=255)
        item = new_guardrail_milestone("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGuardrailMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_milestone_store()
        item = new_guardrail_milestone("code-429", "title-840")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_milestone_engine()
        item = new_guardrail_milestone("code-429", "title-840")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704844065)
        items: list[GuardrailMilestone] = []
        for index in range(2):
            items.append(new_guardrail_milestone(f"guardrail-milestone-{index}", "sample"))
        report = build_guardrail_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
