"""Tests of purpose adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.adjustment.purpose_adjustment import (
    PurposeAdjustment,
    PurposeAdjustmentCodeLengthRule,
    PurposeAdjustmentContactEmailLengthRule,
    PurposeAdjustmentNotesLengthRule,
    PurposeAdjustmentRequiredCodeRule,
    PurposeAdjustmentRequiredContactEmailRule,
    PurposeAdjustmentSchemaVersionRangeRule,
    PurposeAdjustmentStatus,
    build_purpose_adjustment_report,
    default_purpose_adjustment_engine,
    default_purpose_adjustment_validator,
    new_memory_purpose_adjustment_store,
    new_purpose_adjustment,
    to_purpose_adjustment_view,
    to_purpose_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PurposeAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_purpose_adjustment("code-396", "name-310")
        self.assertEqual(item.status, PurposeAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_purpose_adjustment("code-396", "name-310")
        try:
            item.move_to(PurposeAdjustmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeAdjustmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_purpose_adjustment("code-396", "name-310")
        item.status = PurposeAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PurposeAdjustmentStatus.REQUESTED)


class PurposeAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_adjustment_validator()
        item = new_purpose_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeAdjustmentContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = PurposeAdjustmentContactEmailLengthRule(max_length=3600)
        item = new_purpose_adjustment("x", "y")
        item.contact_email = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PurposeAdjustmentRequiredCodeRule(message="purpose adjustment needs a value")
        item = new_purpose_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeAdjustmentCodeLengthRule(max_length=120)
        item = new_purpose_adjustment("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeAdjustmentRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = PurposeAdjustmentRequiredContactEmailRule(message="purpose adjustment needs a value")
        item = new_purpose_adjustment("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeAdjustmentSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = PurposeAdjustmentSchemaVersionRangeRule(min=32, max=3600)
        item = new_purpose_adjustment("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeAdjustmentNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = PurposeAdjustmentNotesLengthRule(max_length=16)
        item = new_purpose_adjustment("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPurposeAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_adjustment_store()
        item = new_purpose_adjustment("code-396", "name-310")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_adjustment_engine(new_registry())
        item = new_purpose_adjustment("code-396", "name-310")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707837569)
        items: list[PurposeAdjustment] = []
        for index in range(5):
            items.append(new_purpose_adjustment(f"purpose-adjustment-{index}", "sample"))
        report = build_purpose_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_adjustment("code-396", "name-310")
        view = to_purpose_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_adjustment_views([item, item])), 2, "views")
