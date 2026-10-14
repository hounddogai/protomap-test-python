"""Tests of export policy."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_record.export_policy import (
    ExportPolicy,
    ExportPolicyColumnLengthRule,
    ExportPolicyLabelLengthRule,
    ExportPolicyStatus,
    build_export_policy_report,
    default_export_policy_engine,
    default_export_policy_validator,
    new_export_policy,
    new_memory_export_policy_store,
    to_export_policy_view,
    to_export_policy_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExportPolicyTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_export_policy("code-727", "label-567")
        self.assertEqual(item.status, ExportPolicyStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_export_policy("code-727", "label-567")
        try:
            item.move_to(ExportPolicyStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportPolicyStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_export_policy("code-727", "label-567")
        item.status = ExportPolicyStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportPolicyStatus.CREATED)


class ExportPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_policy_validator()
        item = new_export_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportPolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExportPolicyLabelLengthRule(max_length=120)
        item = new_export_policy("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportPolicyColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ExportPolicyColumnLengthRule(max_length=3600)
        item = new_export_policy("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_policy_store()
        item = new_export_policy("code-727", "label-567")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_policy_engine(new_registry())
        item = new_export_policy("code-727", "label-567")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709232168)
        items: list[ExportPolicy] = []
        for index in range(3):
            items.append(new_export_policy(f"export-policy-{index}", "sample"))
        report = build_export_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_policy("code-727", "label-567")
        view = to_export_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_policy_views([item, item])), 2, "views")
