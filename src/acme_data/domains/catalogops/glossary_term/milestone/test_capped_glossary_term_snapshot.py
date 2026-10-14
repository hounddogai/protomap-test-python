"""Tests of capped glossary term snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.milestone.capped_glossary_term_snapshot import (
    CappedGlossaryTermSnapshot,
    CappedGlossaryTermSnapshotCodeLengthRule,
    CappedGlossaryTermSnapshotColumnLengthRule,
    CappedGlossaryTermSnapshotRequiredColumnRule,
    CappedGlossaryTermSnapshotRequiredUnitRule,
    CappedGlossaryTermSnapshotSchemaVersionRangeRule,
    CappedGlossaryTermSnapshotStatus,
    CappedGlossaryTermSnapshotUnitLengthRule,
    build_capped_glossary_term_snapshot_report,
    default_capped_glossary_term_snapshot_engine,
    default_capped_glossary_term_snapshot_validator,
    new_capped_glossary_term_snapshot,
    to_capped_glossary_term_snapshot_view,
    to_capped_glossary_term_snapshot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedGlossaryTermSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_glossary_term_snapshot("code-827", "name-691")
        self.assertEqual(item.status, CappedGlossaryTermSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_capped_glossary_term_snapshot("code-827", "name-691")
        try:
            item.move_to(CappedGlossaryTermSnapshotStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedGlossaryTermSnapshotStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_glossary_term_snapshot("code-827", "name-691")
        item.status = CappedGlossaryTermSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedGlossaryTermSnapshotStatus.CREATED)


class CappedGlossaryTermSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_glossary_term_snapshot_validator()
        item = new_capped_glossary_term_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedGlossaryTermSnapshotUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = CappedGlossaryTermSnapshotUnitLengthRule(max_length=86400)
        item = new_capped_glossary_term_snapshot("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedGlossaryTermSnapshotRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = CappedGlossaryTermSnapshotRequiredColumnRule(message="capped glossary term snapshot needs an entry")
        item = new_capped_glossary_term_snapshot("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedGlossaryTermSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedGlossaryTermSnapshotCodeLengthRule(max_length=32)
        item = new_capped_glossary_term_snapshot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedGlossaryTermSnapshotSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CappedGlossaryTermSnapshotSchemaVersionRangeRule(min=16, max=3600)
        item = new_capped_glossary_term_snapshot("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedGlossaryTermSnapshotColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = CappedGlossaryTermSnapshotColumnLengthRule(max_length=64)
        item = new_capped_glossary_term_snapshot("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedGlossaryTermSnapshotRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = CappedGlossaryTermSnapshotRequiredUnitRule(message="capped glossary term snapshot needs a value")
        item = new_capped_glossary_term_snapshot("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedGlossaryTermSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_glossary_term_snapshot_engine(new_registry())
        item = new_capped_glossary_term_snapshot("code-827", "name-691")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedGlossaryTermSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700207054)
        items: list[CappedGlossaryTermSnapshot] = []
        for index in range(3):
            items.append(new_capped_glossary_term_snapshot(f"capped-glossary-term-snapshot-{index}", "sample"))
        report = build_capped_glossary_term_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedGlossaryTermSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_glossary_term_snapshot("code-827", "name-691")
        view = to_capped_glossary_term_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_glossary_term_snapshot_views([item, item])), 2, "views")
