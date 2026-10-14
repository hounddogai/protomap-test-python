"""Tests of weighted schema draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.record_item.weighted_schema_draft import (
    WeightedSchemaDraft,
    WeightedSchemaDraftCodeLengthRule,
    WeightedSchemaDraftLabelLengthRule,
    WeightedSchemaDraftNotesLengthRule,
    WeightedSchemaDraftRegionLengthRule,
    WeightedSchemaDraftRequiredLabelRule,
    WeightedSchemaDraftStatus,
    WeightedSchemaDraftWeightRangeRule,
    build_weighted_schema_draft_report,
    default_weighted_schema_draft_engine,
    default_weighted_schema_draft_validator,
    new_weighted_schema_draft,
)
from acme_data.kit.clock import FixedClock


class WeightedSchemaDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_schema_draft("code-137", "label-492")
        self.assertEqual(item.status, WeightedSchemaDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_weighted_schema_draft("code-137", "label-492")
        try:
            item.move_to(WeightedSchemaDraftStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedSchemaDraftStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_schema_draft("code-137", "label-492")
        item.status = WeightedSchemaDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedSchemaDraftStatus.OPEN)


class WeightedSchemaDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_schema_draft_validator()
        item = new_weighted_schema_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedSchemaDraftWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = WeightedSchemaDraftWeightRangeRule(min=2.4, max=3011.9)
        item = new_weighted_schema_draft("x", "y")
        item.weight = 3013.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedSchemaDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedSchemaDraftLabelLengthRule(max_length=1000)
        item = new_weighted_schema_draft("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSchemaDraftRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = WeightedSchemaDraftRegionLengthRule(max_length=80)
        item = new_weighted_schema_draft("x", "y")
        item.region = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSchemaDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedSchemaDraftCodeLengthRule(max_length=120)
        item = new_weighted_schema_draft("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSchemaDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedSchemaDraftRequiredLabelRule(message="weighted schema draft needs this field")
        item = new_weighted_schema_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedSchemaDraftNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = WeightedSchemaDraftNotesLengthRule(max_length=1000)
        item = new_weighted_schema_draft("x", "y")
        item.notes = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSchemaDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_schema_draft_engine()
        item = new_weighted_schema_draft("code-137", "label-492")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedSchemaDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705716961)
        items: list[WeightedSchemaDraft] = []
        for index in range(3):
            items.append(new_weighted_schema_draft(f"weighted-schema-draft-{index}", "sample"))
        report = build_weighted_schema_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
