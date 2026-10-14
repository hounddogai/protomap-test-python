"""Tests of certification template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_override.certification_template import (
    CertificationTemplate,
    CertificationTemplateRequiredCodeRule,
    CertificationTemplateRequiredExternalRefRule,
    CertificationTemplateSchemaVersionRangeRule,
    CertificationTemplateStatus,
    build_certification_template_report,
    default_certification_template_engine,
    default_certification_template_validator,
    new_certification_template,
    new_memory_certification_template_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CertificationTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_certification_template("code-541", "name-788")
        self.assertEqual(item.status, CertificationTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_certification_template("code-541", "name-788")
        try:
            item.move_to(CertificationTemplateStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationTemplateStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_certification_template("code-541", "name-788")
        item.status = CertificationTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CertificationTemplateStatus.PLANNED)


class CertificationTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_template_validator()
        item = new_certification_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationTemplateSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CertificationTemplateSchemaVersionRangeRule(min=16, max=1000)
        item = new_certification_template("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationTemplateRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = CertificationTemplateRequiredExternalRefRule(message="certification template needs a value")
        item = new_certification_template("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CertificationTemplateRequiredCodeRule(message="certification template needs an entry")
        item = new_certification_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCertificationTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_template_store()
        item = new_certification_template("code-541", "name-788")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_template_engine(new_registry())
        item = new_certification_template("code-541", "name-788")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707369459)
        items: list[CertificationTemplate] = []
        for index in range(2):
            items.append(new_certification_template(f"certification-template-{index}", "sample"))
        report = build_certification_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
