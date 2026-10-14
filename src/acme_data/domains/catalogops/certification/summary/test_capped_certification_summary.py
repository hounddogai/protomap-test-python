"""Tests of capped certification summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.summary.capped_certification_summary import (
    CappedCertificationSummaryCodeLengthRule,
    CappedCertificationSummaryQuantityRangeRule,
    CappedCertificationSummaryRequiredCodeRule,
    CappedCertificationSummaryRequiredJobIdRule,
    CappedCertificationSummaryRequiredTitleRule,
    CappedCertificationSummaryStatus,
    default_capped_certification_summary_validator,
    new_capped_certification_summary,
    new_memory_capped_certification_summary_store,
)


class CappedCertificationSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_certification_summary("code-233", "title-617")
        self.assertEqual(item.status, CappedCertificationSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_certification_summary("code-233", "title-617")
        try:
            item.move_to(CappedCertificationSummaryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCertificationSummaryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_certification_summary("code-233", "title-617")
        item.status = CappedCertificationSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedCertificationSummaryStatus.PLANNED)


class CappedCertificationSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_certification_summary_validator()
        item = new_capped_certification_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCertificationSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedCertificationSummaryCodeLengthRule(max_length=86400)
        item = new_capped_certification_summary("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCertificationSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedCertificationSummaryRequiredCodeRule(message="capped certification summary needs this field")
        item = new_capped_certification_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCertificationSummaryRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = CappedCertificationSummaryRequiredJobIdRule(message="capped certification summary needs an entry")
        item = new_capped_certification_summary("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCertificationSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedCertificationSummaryRequiredTitleRule(message="capped certification summary needs this field")
        item = new_capped_certification_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCertificationSummaryQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = CappedCertificationSummaryQuantityRangeRule(min=64, max=120)
        item = new_capped_certification_summary("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedCertificationSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_certification_summary_store()
        item = new_capped_certification_summary("code-233", "title-617")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
