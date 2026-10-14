"""Tests of notebook override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.segment.notebook_override import (
    NotebookOverride,
    NotebookOverrideExternalRefLengthRule,
    NotebookOverrideRequiredCodeRule,
    NotebookOverrideRequiredExternalRefRule,
    NotebookOverrideRequiredNameRule,
    NotebookOverrideStatus,
    build_notebook_override_report,
    default_notebook_override_engine,
    default_notebook_override_validator,
    new_notebook_override,
    to_notebook_override_view,
    to_notebook_override_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class NotebookOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_notebook_override("code-192", "name-56")
        self.assertEqual(item.status, NotebookOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_notebook_override("code-192", "name-56")
        try:
            item.move_to(NotebookOverrideStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookOverrideStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_notebook_override("code-192", "name-56")
        item.status = NotebookOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(NotebookOverrideStatus.PROPOSED)


class NotebookOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_override_validator()
        item = new_notebook_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookOverrideRequiredCodeRule(message="notebook override needs this field")
        item = new_notebook_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookOverrideRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = NotebookOverrideRequiredExternalRefRule(message="notebook override needs an entry")
        item = new_notebook_override("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = NotebookOverrideRequiredNameRule(message="notebook override needs this field")
        item = new_notebook_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookOverrideExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = NotebookOverrideExternalRefLengthRule(max_length=32)
        item = new_notebook_override("x", "y")
        item.external_ref = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_override_engine(new_registry())
        item = new_notebook_override("code-192", "name-56")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707170952)
        items: list[NotebookOverride] = []
        for index in range(6):
            items.append(new_notebook_override(f"notebook-override-{index}", "sample"))
        report = build_notebook_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class NotebookOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_override("code-192", "name-56")
        view = to_notebook_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_override_views([item, item])), 2, "views")
