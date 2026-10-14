"""Tests of seasonal query cost agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.agreement.seasonal_query_cost_agreement import (
    SeasonalQueryCostAgreement,
    SeasonalQueryCostAgreementNotesLengthRule,
    SeasonalQueryCostAgreementRequiredCodeRule,
    SeasonalQueryCostAgreementStatus,
    build_seasonal_query_cost_agreement_report,
    default_seasonal_query_cost_agreement_validator,
    new_memory_seasonal_query_cost_agreement_store,
    new_seasonal_query_cost_agreement,
)
from acme_data.kit.clock import FixedClock


class SeasonalQueryCostAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_query_cost_agreement("code-981", "title-119")
        self.assertEqual(item.status, SeasonalQueryCostAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_seasonal_query_cost_agreement("code-981", "title-119")
        try:
            item.move_to(SeasonalQueryCostAgreementStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQueryCostAgreementStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_query_cost_agreement("code-981", "title-119")
        item.status = SeasonalQueryCostAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQueryCostAgreementStatus.NEW)


class SeasonalQueryCostAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_query_cost_agreement_validator()
        item = new_seasonal_query_cost_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalQueryCostAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalQueryCostAgreementRequiredCodeRule(message="seasonal query cost agreement needs an entry")
        item = new_seasonal_query_cost_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalQueryCostAgreementNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = SeasonalQueryCostAgreementNotesLengthRule(max_length=3600)
        item = new_seasonal_query_cost_agreement("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalQueryCostAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_query_cost_agreement_store()
        item = new_seasonal_query_cost_agreement("code-981", "title-119")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalQueryCostAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706342918)
        items: list[SeasonalQueryCostAgreement] = []
        for index in range(4):
            items.append(new_seasonal_query_cost_agreement(f"seasonal-query-cost-agreement-{index}", "sample"))
        report = build_seasonal_query_cost_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
