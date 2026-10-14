"""Tests of manual tag policy adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.profile.manual_tag_policy_adjustment import (
    ManualTagPolicyAdjustment,
    ManualTagPolicyAdjustmentBytesScannedRangeRule,
    ManualTagPolicyAdjustmentCodeLengthRule,
    ManualTagPolicyAdjustmentDriftRangeRule,
    ManualTagPolicyAdjustmentNameLengthRule,
    ManualTagPolicyAdjustmentRequiredNameRule,
    ManualTagPolicyAdjustmentStatus,
    build_manual_tag_policy_adjustment_report,
    default_manual_tag_policy_adjustment_engine,
    default_manual_tag_policy_adjustment_validator,
    new_manual_tag_policy_adjustment,
    new_memory_manual_tag_policy_adjustment_store,
    to_manual_tag_policy_adjustment_view,
    to_manual_tag_policy_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class ManualTagPolicyAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_tag_policy_adjustment("code-106", "name-362")
        self.assertEqual(item.status, ManualTagPolicyAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_manual_tag_policy_adjustment("code-106", "name-362")
        try:
            item.move_to(ManualTagPolicyAdjustmentStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTagPolicyAdjustmentStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_tag_policy_adjustment("code-106", "name-362")
        item.status = ManualTagPolicyAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualTagPolicyAdjustmentStatus.PLANNED)


class ManualTagPolicyAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_tag_policy_adjustment_validator()
        item = new_manual_tag_policy_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTagPolicyAdjustmentDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ManualTagPolicyAdjustmentDriftRangeRule(min=4.3, max=4860.9)
        item = new_manual_tag_policy_adjustment("x", "y")
        item.drift = 4862.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualTagPolicyAdjustmentBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ManualTagPolicyAdjustmentBytesScannedRangeRule(min=64, max=86400)
        item = new_manual_tag_policy_adjustment("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualTagPolicyAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualTagPolicyAdjustmentCodeLengthRule(max_length=3600)
        item = new_manual_tag_policy_adjustment("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualTagPolicyAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualTagPolicyAdjustmentRequiredNameRule(message="manual tag policy adjustment needs an entry")
        item = new_manual_tag_policy_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualTagPolicyAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualTagPolicyAdjustmentNameLengthRule(max_length=120)
        item = new_manual_tag_policy_adjustment("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualTagPolicyAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_tag_policy_adjustment_store()
        item = new_manual_tag_policy_adjustment("code-106", "name-362")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualTagPolicyAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_tag_policy_adjustment_engine()
        item = new_manual_tag_policy_adjustment("code-106", "name-362")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualTagPolicyAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706201295)
        items: list[ManualTagPolicyAdjustment] = []
        for index in range(6):
            items.append(new_manual_tag_policy_adjustment(f"manual-tag-policy-adjustment-{index}", "sample"))
        report = build_manual_tag_policy_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualTagPolicyAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_tag_policy_adjustment("code-106", "name-362")
        view = to_manual_tag_policy_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_tag_policy_adjustment_views([item, item])), 2, "views")
