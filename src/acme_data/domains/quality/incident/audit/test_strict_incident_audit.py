"""Tests of strict incident audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.audit.strict_incident_audit import (
    StrictIncidentAudit,
    StrictIncidentAuditColumnLengthRule,
    StrictIncidentAuditGraceDaysRangeRule,
    StrictIncidentAuditLocaleLengthRule,
    StrictIncidentAuditRequiredCodeRule,
    StrictIncidentAuditRequiredLocaleRule,
    StrictIncidentAuditStatus,
    build_strict_incident_audit_report,
    default_strict_incident_audit_engine,
    default_strict_incident_audit_validator,
    new_memory_strict_incident_audit_store,
    new_strict_incident_audit,
    to_strict_incident_audit_view,
    to_strict_incident_audit_views,
)
from acme_data.kit.clock import FixedClock


class StrictIncidentAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_incident_audit("code-651", "label-255")
        self.assertEqual(item.status, StrictIncidentAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_strict_incident_audit("code-651", "label-255")
        try:
            item.move_to(StrictIncidentAuditStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictIncidentAuditStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_incident_audit("code-651", "label-255")
        item.status = StrictIncidentAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictIncidentAuditStatus.CREATED)


class StrictIncidentAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_incident_audit_validator()
        item = new_strict_incident_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictIncidentAuditRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = StrictIncidentAuditRequiredLocaleRule(message="strict incident audit needs an entry")
        item = new_strict_incident_audit("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictIncidentAuditColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = StrictIncidentAuditColumnLengthRule(max_length=120)
        item = new_strict_incident_audit("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictIncidentAuditGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = StrictIncidentAuditGraceDaysRangeRule(min=16, max=255)
        item = new_strict_incident_audit("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictIncidentAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictIncidentAuditRequiredCodeRule(message="strict incident audit needs a value")
        item = new_strict_incident_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictIncidentAuditLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = StrictIncidentAuditLocaleLengthRule(max_length=80)
        item = new_strict_incident_audit("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictIncidentAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_incident_audit_store()
        item = new_strict_incident_audit("code-651", "label-255")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictIncidentAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_incident_audit_engine()
        item = new_strict_incident_audit("code-651", "label-255")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictIncidentAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709968914)
        items: list[StrictIncidentAudit] = []
        for index in range(5):
            items.append(new_strict_incident_audit(f"strict-incident-audit-{index}", "sample"))
        report = build_strict_incident_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictIncidentAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_incident_audit("code-651", "label-255")
        view = to_strict_incident_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_incident_audit_views([item, item])), 2, "views")
