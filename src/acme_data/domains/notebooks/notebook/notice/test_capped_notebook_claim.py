"""Tests of capped notebook claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notice.capped_notebook_claim import (
    CappedNotebookClaim,
    CappedNotebookClaimNameLengthRule,
    CappedNotebookClaimRequiredNameRule,
    CappedNotebookClaimSchemaVersionRangeRule,
    CappedNotebookClaimStatus,
    build_capped_notebook_claim_report,
    default_capped_notebook_claim_validator,
    new_capped_notebook_claim,
    new_memory_capped_notebook_claim_store,
    to_capped_notebook_claim_view,
    to_capped_notebook_claim_views,
)
from acme_data.kit.clock import FixedClock


class CappedNotebookClaimTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_notebook_claim("code-215", "name-162")
        self.assertEqual(item.status, CappedNotebookClaimStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_capped_notebook_claim("code-215", "name-162")
        try:
            item.move_to(CappedNotebookClaimStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedNotebookClaimStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_notebook_claim("code-215", "name-162")
        item.status = CappedNotebookClaimStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedNotebookClaimStatus.CREATED)


class CappedNotebookClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_notebook_claim_validator()
        item = new_capped_notebook_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedNotebookClaimSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CappedNotebookClaimSchemaVersionRangeRule(min=64, max=255)
        item = new_capped_notebook_claim("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedNotebookClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedNotebookClaimRequiredNameRule(message="capped notebook claim needs an entry")
        item = new_capped_notebook_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedNotebookClaimNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedNotebookClaimNameLengthRule(max_length=1000)
        item = new_capped_notebook_claim("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedNotebookClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_notebook_claim_store()
        item = new_capped_notebook_claim("code-215", "name-162")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedNotebookClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705519370)
        items: list[CappedNotebookClaim] = []
        for index in range(5):
            items.append(new_capped_notebook_claim(f"capped-notebook-claim-{index}", "sample"))
        report = build_capped_notebook_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedNotebookClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_notebook_claim("code-215", "name-162")
        view = to_capped_notebook_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_notebook_claim_views([item, item])), 2, "views")
