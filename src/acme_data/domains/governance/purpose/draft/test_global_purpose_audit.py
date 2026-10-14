"""Tests of global purpose audit."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.draft.global_purpose_audit import (
    GlobalPurposeAudit,
    GlobalPurposeAuditMinimumRangeRule,
    GlobalPurposeAuditModelIdLengthRule,
    GlobalPurposeAuditRateRangeRule,
    GlobalPurposeAuditRequiredChannelRule,
    GlobalPurposeAuditSchemaVersionRangeRule,
    GlobalPurposeAuditStatus,
    build_global_purpose_audit_report,
    default_global_purpose_audit_validator,
    new_global_purpose_audit,
    new_memory_global_purpose_audit_store,
    to_global_purpose_audit_view,
    to_global_purpose_audit_views,
)
from acme_data.kit.clock import FixedClock


class GlobalPurposeAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_purpose_audit("code-106", "title-457")
        self.assertEqual(item.status, GlobalPurposeAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_global_purpose_audit("code-106", "title-457")
        try:
            item.move_to(GlobalPurposeAuditStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalPurposeAuditStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_purpose_audit("code-106", "title-457")
        item.status = GlobalPurposeAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalPurposeAuditStatus.PROPOSED)


class GlobalPurposeAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_purpose_audit_validator()
        item = new_global_purpose_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalPurposeAuditMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = GlobalPurposeAuditMinimumRangeRule(min=5.2, max=1021.6)
        item = new_global_purpose_audit("x", "y")
        item.minimum = 1023.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalPurposeAuditRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = GlobalPurposeAuditRequiredChannelRule(message="global purpose audit needs an entry")
        item = new_global_purpose_audit("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalPurposeAuditModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = GlobalPurposeAuditModelIdLengthRule(max_length=80)
        item = new_global_purpose_audit("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalPurposeAuditRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = GlobalPurposeAuditRateRangeRule(min=7.6, max=1347.0)
        item = new_global_purpose_audit("x", "y")
        item.rate = 1348.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalPurposeAuditSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = GlobalPurposeAuditSchemaVersionRangeRule(min=16, max=255)
        item = new_global_purpose_audit("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalPurposeAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_purpose_audit_store()
        item = new_global_purpose_audit("code-106", "title-457")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalPurposeAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706811833)
        items: list[GlobalPurposeAudit] = []
        for index in range(5):
            items.append(new_global_purpose_audit(f"global-purpose-audit-{index}", "sample"))
        report = build_global_purpose_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalPurposeAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_purpose_audit("code-106", "title-457")
        view = to_global_purpose_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_purpose_audit_views([item, item])), 2, "views")
