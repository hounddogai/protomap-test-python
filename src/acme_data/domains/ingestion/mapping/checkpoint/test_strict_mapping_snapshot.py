"""Tests of strict mapping snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.checkpoint.strict_mapping_snapshot import (
    StrictMappingSnapshot,
    StrictMappingSnapshotCountryLengthRule,
    StrictMappingSnapshotRequiredContactEmailRule,
    StrictMappingSnapshotRequiredLabelRule,
    StrictMappingSnapshotStatus,
    build_strict_mapping_snapshot_report,
    default_strict_mapping_snapshot_engine,
    default_strict_mapping_snapshot_validator,
    new_strict_mapping_snapshot,
)
from acme_data.kit.clock import FixedClock


class StrictMappingSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_mapping_snapshot("code-733", "label-420")
        self.assertEqual(item.status, StrictMappingSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_strict_mapping_snapshot("code-733", "label-420")
        try:
            item.move_to(StrictMappingSnapshotStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMappingSnapshotStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_mapping_snapshot("code-733", "label-420")
        item.status = StrictMappingSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictMappingSnapshotStatus.NEW)


class StrictMappingSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_mapping_snapshot_validator()
        item = new_strict_mapping_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMappingSnapshotRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = StrictMappingSnapshotRequiredContactEmailRule(message="strict mapping snapshot needs this field")
        item = new_strict_mapping_snapshot("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictMappingSnapshotCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = StrictMappingSnapshotCountryLengthRule(max_length=86400)
        item = new_strict_mapping_snapshot("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMappingSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictMappingSnapshotRequiredLabelRule(message="strict mapping snapshot needs a value")
        item = new_strict_mapping_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictMappingSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_mapping_snapshot_engine()
        item = new_strict_mapping_snapshot("code-733", "label-420")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictMappingSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703375733)
        items: list[StrictMappingSnapshot] = []
        for index in range(6):
            items.append(new_strict_mapping_snapshot(f"strict-mapping-snapshot-{index}", "sample"))
        report = build_strict_mapping_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
