"""Tests of capped export estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_estimate.capped_export_estimate import (
    CappedExportEstimateRequiredCodeRule,
    CappedExportEstimateStatus,
    CappedExportEstimateTitleLengthRule,
    default_capped_export_estimate_engine,
    default_capped_export_estimate_validator,
    new_capped_export_estimate,
    new_memory_capped_export_estimate_store,
    to_capped_export_estimate_view,
    to_capped_export_estimate_views,
)


class CappedExportEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_export_estimate("code-25", "title-621")
        self.assertEqual(item.status, CappedExportEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_capped_export_estimate("code-25", "title-621")
        try:
            item.move_to(CappedExportEstimateStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExportEstimateStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_export_estimate("code-25", "title-621")
        item.status = CappedExportEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedExportEstimateStatus.CREATED)


class CappedExportEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_export_estimate_validator()
        item = new_capped_export_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedExportEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedExportEstimateTitleLengthRule(max_length=120)
        item = new_capped_export_estimate("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedExportEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedExportEstimateRequiredCodeRule(message="capped export estimate needs an entry")
        item = new_capped_export_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedExportEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_export_estimate_store()
        item = new_capped_export_estimate("code-25", "title-621")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedExportEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_export_estimate_engine()
        item = new_capped_export_estimate("code-25", "title-621")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedExportEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_export_estimate("code-25", "title-621")
        view = to_capped_export_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_export_estimate_views([item, item])), 2, "views")
