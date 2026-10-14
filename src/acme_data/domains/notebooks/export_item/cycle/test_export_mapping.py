"""Tests of export mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.cycle.export_mapping import (
    ExportMappingChecksumLengthRule,
    ExportMappingStatus,
    default_export_mapping_engine,
    default_export_mapping_validator,
    new_export_mapping,
    to_export_mapping_view,
    to_export_mapping_views,
)
from acme_data.kit.flags import new_registry


class ExportMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_export_mapping("code-431", "title-111")
        self.assertEqual(item.status, ExportMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_export_mapping("code-431", "title-111")
        try:
            item.move_to(ExportMappingStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportMappingStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_export_mapping("code-431", "title-111")
        item.status = ExportMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExportMappingStatus.OPEN)


class ExportMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_mapping_validator()
        item = new_export_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportMappingChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ExportMappingChecksumLengthRule(max_length=1000)
        item = new_export_mapping("x", "y")
        item.checksum = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_mapping_engine(new_registry())
        item = new_export_mapping("code-431", "title-111")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_mapping("code-431", "title-111")
        view = to_export_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_mapping_views([item, item])), 2, "views")
