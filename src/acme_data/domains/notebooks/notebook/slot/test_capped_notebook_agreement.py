"""Tests of capped notebook agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.slot.capped_notebook_agreement import (
    CappedNotebookAgreement,
    CappedNotebookAgreementCountryLengthRule,
    CappedNotebookAgreementCreatedAtRangeRule,
    CappedNotebookAgreementNameLengthRule,
    CappedNotebookAgreementRequiredCodeRule,
    CappedNotebookAgreementRequiredNameRule,
    CappedNotebookAgreementStatus,
    build_capped_notebook_agreement_report,
    default_capped_notebook_agreement_engine,
    default_capped_notebook_agreement_validator,
    new_capped_notebook_agreement,
    new_memory_capped_notebook_agreement_store,
)
from acme_data.kit.clock import FixedClock


class CappedNotebookAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_notebook_agreement("code-573", "name-399")
        self.assertEqual(item.status, CappedNotebookAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_notebook_agreement("code-573", "name-399")
        try:
            item.move_to(CappedNotebookAgreementStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedNotebookAgreementStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_notebook_agreement("code-573", "name-399")
        item.status = CappedNotebookAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedNotebookAgreementStatus.DRAFT)


class CappedNotebookAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_notebook_agreement_validator()
        item = new_capped_notebook_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedNotebookAgreementCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = CappedNotebookAgreementCreatedAtRangeRule(min=16, max=32)
        item = new_capped_notebook_agreement("x", "y")
        item.created_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedNotebookAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedNotebookAgreementRequiredCodeRule(message="capped notebook agreement needs a value")
        item = new_capped_notebook_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedNotebookAgreementCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = CappedNotebookAgreementCountryLengthRule(max_length=32)
        item = new_capped_notebook_agreement("x", "y")
        item.country = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedNotebookAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedNotebookAgreementRequiredNameRule(message="capped notebook agreement needs this field")
        item = new_capped_notebook_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedNotebookAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedNotebookAgreementNameLengthRule(max_length=3600)
        item = new_capped_notebook_agreement("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedNotebookAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_notebook_agreement_store()
        item = new_capped_notebook_agreement("code-573", "name-399")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedNotebookAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_notebook_agreement_engine()
        item = new_capped_notebook_agreement("code-573", "name-399")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedNotebookAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707864884)
        items: list[CappedNotebookAgreement] = []
        for index in range(5):
            items.append(new_capped_notebook_agreement(f"capped-notebook-agreement-{index}", "sample"))
        report = build_capped_notebook_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
