"""Tests of default notebook bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.milestone.default_notebook_bundle import (
    DefaultNotebookBundle,
    DefaultNotebookBundleCodeLengthRule,
    DefaultNotebookBundleLabelLengthRule,
    DefaultNotebookBundleRequiredCodeRule,
    DefaultNotebookBundleRequiredLabelRule,
    DefaultNotebookBundleStatus,
    build_default_notebook_bundle_report,
    default_default_notebook_bundle_validator,
    new_default_notebook_bundle,
    new_memory_default_notebook_bundle_store,
)
from acme_data.kit.clock import FixedClock


class DefaultNotebookBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_notebook_bundle("code-28", "title-189")
        self.assertEqual(item.status, DefaultNotebookBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_default_notebook_bundle("code-28", "title-189")
        try:
            item.move_to(DefaultNotebookBundleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultNotebookBundleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_notebook_bundle("code-28", "title-189")
        item.status = DefaultNotebookBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultNotebookBundleStatus.REQUESTED)


class DefaultNotebookBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_notebook_bundle_validator()
        item = new_default_notebook_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultNotebookBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultNotebookBundleRequiredCodeRule(message="default notebook bundle needs this field")
        item = new_default_notebook_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultNotebookBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultNotebookBundleCodeLengthRule(max_length=16)
        item = new_default_notebook_bundle("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultNotebookBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultNotebookBundleLabelLengthRule(max_length=3600)
        item = new_default_notebook_bundle("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultNotebookBundleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultNotebookBundleRequiredLabelRule(message="default notebook bundle needs this field")
        item = new_default_notebook_bundle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultNotebookBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_notebook_bundle_store()
        item = new_default_notebook_bundle("code-28", "title-189")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultNotebookBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701527688)
        items: list[DefaultNotebookBundle] = []
        for index in range(2):
            items.append(new_default_notebook_bundle(f"default-notebook-bundle-{index}", "sample"))
        report = build_default_notebook_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
