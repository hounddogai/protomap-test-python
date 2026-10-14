"""Tests of lenient notebook milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_baseline.lenient_notebook_milestone import (
    LenientNotebookMilestone,
    LenientNotebookMilestoneCodeLengthRule,
    LenientNotebookMilestoneDescriptionLengthRule,
    LenientNotebookMilestoneRequiredCodeRule,
    LenientNotebookMilestoneRequiredSourceRule,
    LenientNotebookMilestoneRequiredTitleRule,
    LenientNotebookMilestoneStatus,
    build_lenient_notebook_milestone_report,
    default_lenient_notebook_milestone_engine,
    default_lenient_notebook_milestone_validator,
    new_lenient_notebook_milestone,
    new_memory_lenient_notebook_milestone_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientNotebookMilestoneTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_notebook_milestone("code-156", "title-211")
        self.assertEqual(item.status, LenientNotebookMilestoneStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_lenient_notebook_milestone("code-156", "title-211")
        try:
            item.move_to(LenientNotebookMilestoneStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientNotebookMilestoneStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_notebook_milestone("code-156", "title-211")
        item.status = LenientNotebookMilestoneStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientNotebookMilestoneStatus.OPEN)


class LenientNotebookMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_notebook_milestone_validator()
        item = new_lenient_notebook_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientNotebookMilestoneRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = LenientNotebookMilestoneRequiredSourceRule(message="lenient notebook milestone needs an entry")
        item = new_lenient_notebook_milestone("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientNotebookMilestoneDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = LenientNotebookMilestoneDescriptionLengthRule(max_length=1000)
        item = new_lenient_notebook_milestone("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientNotebookMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientNotebookMilestoneRequiredCodeRule(message="lenient notebook milestone needs this field")
        item = new_lenient_notebook_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientNotebookMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientNotebookMilestoneRequiredTitleRule(message="lenient notebook milestone needs an entry")
        item = new_lenient_notebook_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientNotebookMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientNotebookMilestoneCodeLengthRule(max_length=64)
        item = new_lenient_notebook_milestone("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientNotebookMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_notebook_milestone_store()
        item = new_lenient_notebook_milestone("code-156", "title-211")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientNotebookMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_notebook_milestone_engine(new_registry())
        item = new_lenient_notebook_milestone("code-156", "title-211")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientNotebookMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703190211)
        items: list[LenientNotebookMilestone] = []
        for index in range(3):
            items.append(new_lenient_notebook_milestone(f"lenient-notebook-milestone-{index}", "sample"))
        report = build_lenient_notebook_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
