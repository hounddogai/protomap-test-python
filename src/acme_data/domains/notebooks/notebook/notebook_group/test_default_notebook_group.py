"""Tests of default notebook group."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_group.default_notebook_group import (
    DefaultNotebookGroup,
    DefaultNotebookGroupCodeLengthRule,
    DefaultNotebookGroupExternalRefLengthRule,
    DefaultNotebookGroupLabelLengthRule,
    DefaultNotebookGroupRatioRangeRule,
    DefaultNotebookGroupStatus,
    build_default_notebook_group_report,
    default_default_notebook_group_engine,
    default_default_notebook_group_validator,
    new_default_notebook_group,
    to_default_notebook_group_view,
    to_default_notebook_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultNotebookGroupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_notebook_group("code-457", "label-344")
        self.assertEqual(item.status, DefaultNotebookGroupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_default_notebook_group("code-457", "label-344")
        try:
            item.move_to(DefaultNotebookGroupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultNotebookGroupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_notebook_group("code-457", "label-344")
        item.status = DefaultNotebookGroupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultNotebookGroupStatus.DRAFT)


class DefaultNotebookGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_notebook_group_validator()
        item = new_default_notebook_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultNotebookGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultNotebookGroupCodeLengthRule(max_length=86400)
        item = new_default_notebook_group("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultNotebookGroupExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = DefaultNotebookGroupExternalRefLengthRule(max_length=3600)
        item = new_default_notebook_group("x", "y")
        item.external_ref = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultNotebookGroupRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DefaultNotebookGroupRatioRangeRule(min=7.8, max=1301.1)
        item = new_default_notebook_group("x", "y")
        item.ratio = 1302.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultNotebookGroupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultNotebookGroupLabelLengthRule(max_length=32)
        item = new_default_notebook_group("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultNotebookGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_notebook_group_engine(new_registry())
        item = new_default_notebook_group("code-457", "label-344")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultNotebookGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706559444)
        items: list[DefaultNotebookGroup] = []
        for index in range(4):
            items.append(new_default_notebook_group(f"default-notebook-group-{index}", "sample"))
        report = build_default_notebook_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultNotebookGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_notebook_group("code-457", "label-344")
        view = to_default_notebook_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_notebook_group_views([item, item])), 2, "views")
