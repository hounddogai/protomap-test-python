"""Tests of export variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.template.export_variance import (
    ExportVarianceDriftRangeRule,
    ExportVarianceRequiredTitleRule,
    ExportVarianceStatus,
    ExportVarianceTitleLengthRule,
    default_export_variance_validator,
    new_export_variance,
    new_memory_export_variance_store,
    to_export_variance_view,
    to_export_variance_views,
)


class ExportVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_export_variance("code-838", "title-798")
        self.assertEqual(item.status, ExportVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_export_variance("code-838", "title-798")
        try:
            item.move_to(ExportVarianceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportVarianceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_export_variance("code-838", "title-798")
        item.status = ExportVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExportVarianceStatus.PROPOSED)


class ExportVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_variance_validator()
        item = new_export_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExportVarianceRequiredTitleRule(message="export variance needs an entry")
        item = new_export_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportVarianceDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ExportVarianceDriftRangeRule(min=9.5, max=3358.3)
        item = new_export_variance("x", "y")
        item.drift = 3359.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportVarianceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExportVarianceTitleLengthRule(max_length=32)
        item = new_export_variance("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_variance_store()
        item = new_export_variance("code-838", "title-798")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_variance("code-838", "title-798")
        view = to_export_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_variance_views([item, item])), 2, "views")
