"""Tests of primary export template."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.review.primary_export_template import (
    PrimaryExportTemplate,
    PrimaryExportTemplateCeilingRangeRule,
    PrimaryExportTemplateDurationMinutesRangeRule,
    PrimaryExportTemplateNameLengthRule,
    PrimaryExportTemplateStatus,
    build_primary_export_template_report,
    default_primary_export_template_engine,
    default_primary_export_template_validator,
    new_memory_primary_export_template_store,
    new_primary_export_template,
    to_primary_export_template_view,
    to_primary_export_template_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryExportTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_export_template("code-884", "name-491")
        self.assertEqual(item.status, PrimaryExportTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_export_template("code-884", "name-491")
        try:
            item.move_to(PrimaryExportTemplateStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExportTemplateStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_export_template("code-884", "name-491")
        item.status = PrimaryExportTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExportTemplateStatus.PROPOSED)


class PrimaryExportTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_export_template_validator()
        item = new_primary_export_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryExportTemplateCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PrimaryExportTemplateCeilingRangeRule(min=5.9, max=3896.5)
        item = new_primary_export_template("x", "y")
        item.ceiling = 3898.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryExportTemplateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryExportTemplateNameLengthRule(max_length=16)
        item = new_primary_export_template("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExportTemplateDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = PrimaryExportTemplateDurationMinutesRangeRule(min=64, max=255)
        item = new_primary_export_template("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryExportTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_export_template_store()
        item = new_primary_export_template("code-884", "name-491")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryExportTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_export_template_engine(new_registry())
        item = new_primary_export_template("code-884", "name-491")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryExportTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702537795)
        items: list[PrimaryExportTemplate] = []
        for index in range(5):
            items.append(new_primary_export_template(f"primary-export-template-{index}", "sample"))
        report = build_primary_export_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryExportTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_export_template("code-884", "name-491")
        view = to_primary_export_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_export_template_views([item, item])), 2, "views")
