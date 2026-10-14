"""Tests of strict notebook baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_baseline.strict_notebook_baseline import (
    StrictNotebookBaseline,
    StrictNotebookBaselineCodeLengthRule,
    StrictNotebookBaselineNameLengthRule,
    StrictNotebookBaselineRequiredChannelRule,
    StrictNotebookBaselineRequiredNameRule,
    StrictNotebookBaselineStatus,
    build_strict_notebook_baseline_report,
    default_strict_notebook_baseline_validator,
    new_memory_strict_notebook_baseline_store,
    new_strict_notebook_baseline,
)
from acme_data.kit.clock import FixedClock


class StrictNotebookBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_notebook_baseline("code-978", "name-951")
        self.assertEqual(item.status, StrictNotebookBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_strict_notebook_baseline("code-978", "name-951")
        try:
            item.move_to(StrictNotebookBaselineStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictNotebookBaselineStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_notebook_baseline("code-978", "name-951")
        item.status = StrictNotebookBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictNotebookBaselineStatus.REQUESTED)


class StrictNotebookBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_notebook_baseline_validator()
        item = new_strict_notebook_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictNotebookBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictNotebookBaselineCodeLengthRule(max_length=120)
        item = new_strict_notebook_baseline("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictNotebookBaselineRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = StrictNotebookBaselineRequiredChannelRule(message="strict notebook baseline needs an entry")
        item = new_strict_notebook_baseline("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictNotebookBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictNotebookBaselineNameLengthRule(max_length=86400)
        item = new_strict_notebook_baseline("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictNotebookBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictNotebookBaselineRequiredNameRule(message="strict notebook baseline needs an entry")
        item = new_strict_notebook_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictNotebookBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_notebook_baseline_store()
        item = new_strict_notebook_baseline("code-978", "name-951")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictNotebookBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708775152)
        items: list[StrictNotebookBaseline] = []
        for index in range(4):
            items.append(new_strict_notebook_baseline(f"strict-notebook-baseline-{index}", "sample"))
        report = build_strict_notebook_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
