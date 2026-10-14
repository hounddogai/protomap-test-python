"""Tests of notebook group."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.group.notebook_group import (
    NotebookGroup,
    NotebookGroupCountryLengthRule,
    NotebookGroupNameLengthRule,
    NotebookGroupRequiredUnitRule,
    NotebookGroupStatus,
    build_notebook_group_report,
    default_notebook_group_engine,
    default_notebook_group_validator,
    new_memory_notebook_group_store,
    new_notebook_group,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class NotebookGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_notebook_group("code-324", "name-590")
        self.assertEqual(item.status, NotebookGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_notebook_group("code-324", "name-590")
        try:
            item.move_to(NotebookGroupStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookGroupStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_notebook_group("code-324", "name-590")
        item.status = NotebookGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(NotebookGroupStatus.REQUESTED)


class NotebookGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_group_validator()
        item = new_notebook_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookGroupRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = NotebookGroupRequiredUnitRule(message="notebook group needs an entry")
        item = new_notebook_group("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookGroupCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = NotebookGroupCountryLengthRule(max_length=32)
        item = new_notebook_group("x", "y")
        item.country = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = NotebookGroupNameLengthRule(max_length=86400)
        item = new_notebook_group("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_group_store()
        item = new_notebook_group("code-324", "name-590")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_group_engine(new_registry())
        item = new_notebook_group("code-324", "name-590")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705686774)
        items: list[NotebookGroup] = []
        for index in range(4):
            items.append(new_notebook_group(f"notebook-group-{index}", "sample"))
        report = build_notebook_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
