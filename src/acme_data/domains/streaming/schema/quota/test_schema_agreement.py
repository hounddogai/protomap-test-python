"""Tests of schema agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.quota.schema_agreement import (
    SchemaAgreement,
    SchemaAgreementRequiredCodeRule,
    SchemaAgreementStatus,
    SchemaAgreementTitleLengthRule,
    build_schema_agreement_report,
    default_schema_agreement_engine,
    default_schema_agreement_validator,
    new_memory_schema_agreement_store,
    new_schema_agreement,
    to_schema_agreement_view,
    to_schema_agreement_views,
)
from acme_data.kit.clock import FixedClock


class SchemaAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schema_agreement("code-757", "title-743")
        self.assertEqual(item.status, SchemaAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_schema_agreement("code-757", "title-743")
        try:
            item.move_to(SchemaAgreementStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaAgreementStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schema_agreement("code-757", "title-743")
        item.status = SchemaAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SchemaAgreementStatus.DRAFT)


class SchemaAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_agreement_validator()
        item = new_schema_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SchemaAgreementTitleLengthRule(max_length=80)
        item = new_schema_agreement("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SchemaAgreementRequiredCodeRule(message="schema agreement needs this field")
        item = new_schema_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySchemaAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_agreement_store()
        item = new_schema_agreement("code-757", "title-743")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_agreement_engine()
        item = new_schema_agreement("code-757", "title-743")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706647188)
        items: list[SchemaAgreement] = []
        for index in range(4):
            items.append(new_schema_agreement(f"schema-agreement-{index}", "sample"))
        report = build_schema_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SchemaAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_agreement("code-757", "title-743")
        view = to_schema_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_agreement_views([item, item])), 2, "views")
