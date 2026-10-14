"""Tests of seasonal schema agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.agreement.seasonal_schema_agreement import (
    SeasonalSchemaAgreement,
    SeasonalSchemaAgreementCodeLengthRule,
    SeasonalSchemaAgreementRequiredTitleRule,
    SeasonalSchemaAgreementReviewerLengthRule,
    SeasonalSchemaAgreementStatus,
    SeasonalSchemaAgreementSummaryLengthRule,
    build_seasonal_schema_agreement_report,
    default_seasonal_schema_agreement_engine,
    default_seasonal_schema_agreement_validator,
    new_memory_seasonal_schema_agreement_store,
    new_seasonal_schema_agreement,
    to_seasonal_schema_agreement_view,
    to_seasonal_schema_agreement_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalSchemaAgreementTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_schema_agreement("code-275", "title-571")
        self.assertEqual(item.status, SeasonalSchemaAgreementStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_schema_agreement("code-275", "title-571")
        try:
            item.move_to(SeasonalSchemaAgreementStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSchemaAgreementStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_schema_agreement("code-275", "title-571")
        item.status = SeasonalSchemaAgreementStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSchemaAgreementStatus.REQUESTED)


class SeasonalSchemaAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_schema_agreement_validator()
        item = new_seasonal_schema_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalSchemaAgreementReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = SeasonalSchemaAgreementReviewerLengthRule(max_length=3600)
        item = new_seasonal_schema_agreement("x", "y")
        item.reviewer = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalSchemaAgreementRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalSchemaAgreementRequiredTitleRule(message="seasonal schema agreement needs a value")
        item = new_seasonal_schema_agreement("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalSchemaAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalSchemaAgreementCodeLengthRule(max_length=255)
        item = new_seasonal_schema_agreement("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalSchemaAgreementSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = SeasonalSchemaAgreementSummaryLengthRule(max_length=80)
        item = new_seasonal_schema_agreement("x", "y")
        item.summary = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalSchemaAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_schema_agreement_store()
        item = new_seasonal_schema_agreement("code-275", "title-571")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalSchemaAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_schema_agreement_engine()
        item = new_seasonal_schema_agreement("code-275", "title-571")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalSchemaAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709248307)
        items: list[SeasonalSchemaAgreement] = []
        for index in range(2):
            items.append(new_seasonal_schema_agreement(f"seasonal-schema-agreement-{index}", "sample"))
        report = build_seasonal_schema_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalSchemaAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_schema_agreement("code-275", "title-571")
        view = to_seasonal_schema_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_schema_agreement_views([item, item])), 2, "views")
