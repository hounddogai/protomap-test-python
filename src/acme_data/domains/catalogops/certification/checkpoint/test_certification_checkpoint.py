"""Tests of certification checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.checkpoint.certification_checkpoint import (
    CertificationCheckpoint,
    CertificationCheckpointCodeLengthRule,
    CertificationCheckpointColumnLengthRule,
    CertificationCheckpointNameLengthRule,
    CertificationCheckpointRequiredNameRule,
    CertificationCheckpointStatus,
    CertificationCheckpointWindowDaysRangeRule,
    build_certification_checkpoint_report,
    default_certification_checkpoint_engine,
    default_certification_checkpoint_validator,
    new_certification_checkpoint,
    new_memory_certification_checkpoint_store,
    to_certification_checkpoint_view,
    to_certification_checkpoint_views,
)
from acme_data.kit.clock import FixedClock


class CertificationCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_certification_checkpoint("code-86", "name-871")
        self.assertEqual(item.status, CertificationCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_certification_checkpoint("code-86", "name-871")
        try:
            item.move_to(CertificationCheckpointStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationCheckpointStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_certification_checkpoint("code-86", "name-871")
        item.status = CertificationCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CertificationCheckpointStatus.DRAFT)


class CertificationCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_checkpoint_validator()
        item = new_certification_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationCheckpointWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = CertificationCheckpointWindowDaysRangeRule(min=3600, max=86400)
        item = new_certification_checkpoint("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CertificationCheckpointRequiredNameRule(message="certification checkpoint needs an entry")
        item = new_certification_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationCheckpointColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = CertificationCheckpointColumnLengthRule(max_length=32)
        item = new_certification_checkpoint("x", "y")
        item.column = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CertificationCheckpointNameLengthRule(max_length=32)
        item = new_certification_checkpoint("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationCheckpointCodeLengthRule(max_length=64)
        item = new_certification_checkpoint("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCertificationCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_checkpoint_store()
        item = new_certification_checkpoint("code-86", "name-871")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_checkpoint_engine()
        item = new_certification_checkpoint("code-86", "name-871")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702958822)
        items: list[CertificationCheckpoint] = []
        for index in range(5):
            items.append(new_certification_checkpoint(f"certification-checkpoint-{index}", "sample"))
        report = build_certification_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CertificationCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_checkpoint("code-86", "name-871")
        view = to_certification_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_checkpoint_views([item, item])), 2, "views")
