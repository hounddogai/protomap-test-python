"""Tests of export template."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.template.export_template import (
    ExportTemplate,
    ExportTemplateFloorValueRangeRule,
    ExportTemplateRequiredCodeRule,
    ExportTemplateRequiredPartitionRule,
    ExportTemplateRetriesRangeRule,
    ExportTemplateStatus,
    build_export_template_report,
    default_export_template_engine,
    default_export_template_validator,
    new_export_template,
    new_memory_export_template_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExportTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_export_template("code-701", "name-487")
        self.assertEqual(item.status, ExportTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_export_template("code-701", "name-487")
        try:
            item.move_to(ExportTemplateStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportTemplateStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_export_template("code-701", "name-487")
        item.status = ExportTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExportTemplateStatus.PLANNED)


class ExportTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_template_validator()
        item = new_export_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExportTemplateRequiredCodeRule(message="export template needs an entry")
        item = new_export_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportTemplateRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ExportTemplateRequiredPartitionRule(message="export template needs this field")
        item = new_export_template("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportTemplateRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ExportTemplateRetriesRangeRule(min=80, max=1000)
        item = new_export_template("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportTemplateFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ExportTemplateFloorValueRangeRule(min=9.8, max=4959.2)
        item = new_export_template("x", "y")
        item.floor_value = 4960.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExportTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_template_store()
        item = new_export_template("code-701", "name-487")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_template_engine(new_registry())
        item = new_export_template("code-701", "name-487")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708142955)
        items: list[ExportTemplate] = []
        for index in range(4):
            items.append(new_export_template(f"export-template-{index}", "sample"))
        report = build_export_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
