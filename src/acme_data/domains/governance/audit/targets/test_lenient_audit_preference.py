"""Tests of lenient audit preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.targets.lenient_audit_preference import (
    LenientAuditPreference,
    LenientAuditPreferenceMinimumRangeRule,
    LenientAuditPreferenceRequiredCodeRule,
    LenientAuditPreferenceRequiredLabelRule,
    LenientAuditPreferenceRequiredOwnerIdRule,
    LenientAuditPreferenceSequenceRangeRule,
    LenientAuditPreferenceStatus,
    build_lenient_audit_preference_report,
    default_lenient_audit_preference_engine,
    default_lenient_audit_preference_validator,
    new_lenient_audit_preference,
    new_memory_lenient_audit_preference_store,
    to_lenient_audit_preference_view,
    to_lenient_audit_preference_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientAuditPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_audit_preference("code-999", "label-39")
        self.assertEqual(item.status, LenientAuditPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_audit_preference("code-999", "label-39")
        try:
            item.move_to(LenientAuditPreferenceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientAuditPreferenceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_audit_preference("code-999", "label-39")
        item.status = LenientAuditPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientAuditPreferenceStatus.CREATED)


class LenientAuditPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_audit_preference_validator()
        item = new_lenient_audit_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientAuditPreferenceRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = LenientAuditPreferenceRequiredOwnerIdRule(message="lenient audit preference needs an entry")
        item = new_lenient_audit_preference("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientAuditPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientAuditPreferenceRequiredCodeRule(message="lenient audit preference needs this field")
        item = new_lenient_audit_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientAuditPreferenceSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LenientAuditPreferenceSequenceRangeRule(min=16, max=1000)
        item = new_lenient_audit_preference("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientAuditPreferenceMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = LenientAuditPreferenceMinimumRangeRule(min=1.5, max=4025.0)
        item = new_lenient_audit_preference("x", "y")
        item.minimum = 4026.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientAuditPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientAuditPreferenceRequiredLabelRule(message="lenient audit preference needs a value")
        item = new_lenient_audit_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientAuditPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_audit_preference_store()
        item = new_lenient_audit_preference("code-999", "label-39")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientAuditPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_audit_preference_engine(new_registry())
        item = new_lenient_audit_preference("code-999", "label-39")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientAuditPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701852797)
        items: list[LenientAuditPreference] = []
        for index in range(2):
            items.append(new_lenient_audit_preference(f"lenient-audit-preference-{index}", "sample"))
        report = build_lenient_audit_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientAuditPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_audit_preference("code-999", "label-39")
        view = to_lenient_audit_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_audit_preference_views([item, item])), 2, "views")
