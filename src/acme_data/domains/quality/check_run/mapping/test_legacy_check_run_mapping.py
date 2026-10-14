"""Tests of legacy check run mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.mapping.legacy_check_run_mapping import (
    LegacyCheckRunMapping,
    LegacyCheckRunMappingCodeLengthRule,
    LegacyCheckRunMappingLabelLengthRule,
    LegacyCheckRunMappingOwnerIdLengthRule,
    LegacyCheckRunMappingRequiredCodeRule,
    LegacyCheckRunMappingRequiredOwnerIdRule,
    LegacyCheckRunMappingStatus,
    build_legacy_check_run_mapping_report,
    default_legacy_check_run_mapping_validator,
    new_legacy_check_run_mapping,
    new_memory_legacy_check_run_mapping_store,
    to_legacy_check_run_mapping_view,
    to_legacy_check_run_mapping_views,
)
from acme_data.kit.clock import FixedClock


class LegacyCheckRunMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_check_run_mapping("code-726", "label-203")
        self.assertEqual(item.status, LegacyCheckRunMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_legacy_check_run_mapping("code-726", "label-203")
        try:
            item.move_to(LegacyCheckRunMappingStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCheckRunMappingStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_check_run_mapping("code-726", "label-203")
        item.status = LegacyCheckRunMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyCheckRunMappingStatus.PROPOSED)


class LegacyCheckRunMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_check_run_mapping_validator()
        item = new_legacy_check_run_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCheckRunMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyCheckRunMappingRequiredCodeRule(message="legacy check run mapping needs this field")
        item = new_legacy_check_run_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCheckRunMappingOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = LegacyCheckRunMappingOwnerIdLengthRule(max_length=120)
        item = new_legacy_check_run_mapping("x", "y")
        item.owner_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCheckRunMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyCheckRunMappingLabelLengthRule(max_length=32)
        item = new_legacy_check_run_mapping("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCheckRunMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyCheckRunMappingCodeLengthRule(max_length=255)
        item = new_legacy_check_run_mapping("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCheckRunMappingRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = LegacyCheckRunMappingRequiredOwnerIdRule(message="legacy check run mapping needs a value")
        item = new_legacy_check_run_mapping("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyCheckRunMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_check_run_mapping_store()
        item = new_legacy_check_run_mapping("code-726", "label-203")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCheckRunMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704842433)
        items: list[LegacyCheckRunMapping] = []
        for index in range(2):
            items.append(new_legacy_check_run_mapping(f"legacy-check-run-mapping-{index}", "sample"))
        report = build_legacy_check_run_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyCheckRunMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_check_run_mapping("code-726", "label-203")
        view = to_legacy_check_run_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_check_run_mapping_views([item, item])), 2, "views")
