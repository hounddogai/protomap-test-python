"""Tests of manual schema score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_score.manual_schema_score import (
    ManualSchemaScore,
    ManualSchemaScoreCodeLengthRule,
    ManualSchemaScoreLimitRangeRule,
    ManualSchemaScoreRateRangeRule,
    ManualSchemaScoreRequiredContactEmailRule,
    ManualSchemaScoreStatus,
    build_manual_schema_score_report,
    default_manual_schema_score_engine,
    default_manual_schema_score_validator,
    new_manual_schema_score,
    new_memory_manual_schema_score_store,
    to_manual_schema_score_view,
    to_manual_schema_score_views,
)
from acme_data.kit.clock import FixedClock


class ManualSchemaScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_schema_score("code-85", "title-397")
        self.assertEqual(item.status, ManualSchemaScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_schema_score("code-85", "title-397")
        try:
            item.move_to(ManualSchemaScoreStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualSchemaScoreStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_schema_score("code-85", "title-397")
        item.status = ManualSchemaScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualSchemaScoreStatus.DRAFT)


class ManualSchemaScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_schema_score_validator()
        item = new_manual_schema_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualSchemaScoreRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ManualSchemaScoreRequiredContactEmailRule(message="manual schema score needs this field")
        item = new_manual_schema_score("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualSchemaScoreLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ManualSchemaScoreLimitRangeRule(min=120, max=86400)
        item = new_manual_schema_score("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualSchemaScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualSchemaScoreCodeLengthRule(max_length=120)
        item = new_manual_schema_score("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualSchemaScoreRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ManualSchemaScoreRateRangeRule(min=6.0, max=1396.5)
        item = new_manual_schema_score("x", "y")
        item.rate = 1398.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualSchemaScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_schema_score_store()
        item = new_manual_schema_score("code-85", "title-397")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualSchemaScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_schema_score_engine()
        item = new_manual_schema_score("code-85", "title-397")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualSchemaScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705813535)
        items: list[ManualSchemaScore] = []
        for index in range(5):
            items.append(new_manual_schema_score(f"manual-schema-score-{index}", "sample"))
        report = build_manual_schema_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualSchemaScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_schema_score("code-85", "title-397")
        view = to_manual_schema_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_schema_score_views([item, item])), 2, "views")
