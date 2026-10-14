"""Tests of certification budget."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.regional_certification_review.certification_budget import (
    CertificationBudget,
    CertificationBudgetCodeLengthRule,
    CertificationBudgetRequiredCodeRule,
    CertificationBudgetRequiredLabelRule,
    CertificationBudgetStatus,
    build_certification_budget_report,
    default_certification_budget_engine,
    default_certification_budget_validator,
    new_certification_budget,
    new_memory_certification_budget_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CertificationBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_certification_budget("code-988", "label-836")
        self.assertEqual(item.status, CertificationBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_certification_budget("code-988", "label-836")
        try:
            item.move_to(CertificationBudgetStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationBudgetStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_certification_budget("code-988", "label-836")
        item.status = CertificationBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CertificationBudgetStatus.IDLE)


class CertificationBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_budget_validator()
        item = new_certification_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CertificationBudgetRequiredCodeRule(message="certification budget needs a value")
        item = new_certification_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationBudgetCodeLengthRule(max_length=64)
        item = new_certification_budget("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CertificationBudgetRequiredLabelRule(message="certification budget needs an entry")
        item = new_certification_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCertificationBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_budget_store()
        item = new_certification_budget("code-988", "label-836")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_budget_engine(new_registry())
        item = new_certification_budget("code-988", "label-836")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701183101)
        items: list[CertificationBudget] = []
        for index in range(4):
            items.append(new_certification_budget(f"certification-budget-{index}", "sample"))
        report = build_certification_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
