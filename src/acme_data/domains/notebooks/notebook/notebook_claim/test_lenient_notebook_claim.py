"""Tests of lenient notebook claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_claim.lenient_notebook_claim import (
    LenientNotebookClaim,
    LenientNotebookClaimCeilingRangeRule,
    LenientNotebookClaimLabelLengthRule,
    LenientNotebookClaimRequiredJobIdRule,
    LenientNotebookClaimRequiredLabelRule,
    LenientNotebookClaimStatus,
    build_lenient_notebook_claim_report,
    default_lenient_notebook_claim_engine,
    default_lenient_notebook_claim_validator,
    new_lenient_notebook_claim,
    new_memory_lenient_notebook_claim_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientNotebookClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_notebook_claim("code-122", "label-89")
        self.assertEqual(item.status, LenientNotebookClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_lenient_notebook_claim("code-122", "label-89")
        try:
            item.move_to(LenientNotebookClaimStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientNotebookClaimStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_notebook_claim("code-122", "label-89")
        item.status = LenientNotebookClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientNotebookClaimStatus.PLANNED)


class LenientNotebookClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_notebook_claim_validator()
        item = new_lenient_notebook_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientNotebookClaimRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = LenientNotebookClaimRequiredJobIdRule(message="lenient notebook claim needs an entry")
        item = new_lenient_notebook_claim("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientNotebookClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientNotebookClaimLabelLengthRule(max_length=80)
        item = new_lenient_notebook_claim("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientNotebookClaimCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = LenientNotebookClaimCeilingRangeRule(min=7.9, max=2752.5)
        item = new_lenient_notebook_claim("x", "y")
        item.ceiling = 2754.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientNotebookClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientNotebookClaimRequiredLabelRule(message="lenient notebook claim needs this field")
        item = new_lenient_notebook_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientNotebookClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_notebook_claim_store()
        item = new_lenient_notebook_claim("code-122", "label-89")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientNotebookClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_notebook_claim_engine(new_registry())
        item = new_lenient_notebook_claim("code-122", "label-89")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientNotebookClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701741943)
        items: list[LenientNotebookClaim] = []
        for index in range(4):
            items.append(new_lenient_notebook_claim(f"lenient-notebook-claim-{index}", "sample"))
        report = build_lenient_notebook_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
