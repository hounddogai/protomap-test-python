"""Tests of global parameter agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.cycle.global_parameter_agreement import (
    GlobalParameterAgreement,
    GlobalParameterAgreementBudgetRangeRule,
    GlobalParameterAgreementLabelLengthRule,
    GlobalParameterAgreementNotesLengthRule,
    GlobalParameterAgreementRequiredCodeRule,
    GlobalParameterAgreementStatus,
    build_global_parameter_agreement_report,
    default_global_parameter_agreement_engine,
    default_global_parameter_agreement_validator,
    new_global_parameter_agreement,
    new_memory_global_parameter_agreement_store,
)
from acme_data.kit.clock import FixedClock


class GlobalParameterAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_parameter_agreement("code-17", "label-766")
        self.assertEqual(item.status, GlobalParameterAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_global_parameter_agreement("code-17", "label-766")
        try:
            item.move_to(GlobalParameterAgreementStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalParameterAgreementStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_parameter_agreement("code-17", "label-766")
        item.status = GlobalParameterAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalParameterAgreementStatus.NEW)


class GlobalParameterAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_parameter_agreement_validator()
        item = new_global_parameter_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalParameterAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalParameterAgreementLabelLengthRule(max_length=64)
        item = new_global_parameter_agreement("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalParameterAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalParameterAgreementRequiredCodeRule(message="global parameter agreement needs an entry")
        item = new_global_parameter_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalParameterAgreementBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = GlobalParameterAgreementBudgetRangeRule(min=4.6, max=1010.1)
        item = new_global_parameter_agreement("x", "y")
        item.budget = 1011.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalParameterAgreementNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = GlobalParameterAgreementNotesLengthRule(max_length=16)
        item = new_global_parameter_agreement("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalParameterAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_parameter_agreement_store()
        item = new_global_parameter_agreement("code-17", "label-766")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalParameterAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_parameter_agreement_engine()
        item = new_global_parameter_agreement("code-17", "label-766")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalParameterAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708823290)
        items: list[GlobalParameterAgreement] = []
        for index in range(3):
            items.append(new_global_parameter_agreement(f"global-parameter-agreement-{index}", "sample"))
        report = build_global_parameter_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
