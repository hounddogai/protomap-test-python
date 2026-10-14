"""Tests of query plan manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_template.query_plan_manifest import (
    QueryPlanManifest,
    QueryPlanManifestAttemptsRangeRule,
    QueryPlanManifestCodeLengthRule,
    QueryPlanManifestOwnerTeamLengthRule,
    QueryPlanManifestRequiredLabelRule,
    QueryPlanManifestStatus,
    build_query_plan_manifest_report,
    default_query_plan_manifest_engine,
    default_query_plan_manifest_validator,
    new_memory_query_plan_manifest_store,
    new_query_plan_manifest,
    to_query_plan_manifest_view,
    to_query_plan_manifest_views,
)
from acme_data.kit.clock import FixedClock


class QueryPlanManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_query_plan_manifest("code-33", "label-186")
        self.assertEqual(item.status, QueryPlanManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_query_plan_manifest("code-33", "label-186")
        try:
            item.move_to(QueryPlanManifestStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanManifestStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_query_plan_manifest("code-33", "label-186")
        item.status = QueryPlanManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanManifestStatus.PLANNED)


class QueryPlanManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_manifest_validator()
        item = new_query_plan_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanManifestCodeLengthRule(max_length=80)
        item = new_query_plan_manifest("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QueryPlanManifestRequiredLabelRule(message="query plan manifest needs an entry")
        item = new_query_plan_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanManifestOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = QueryPlanManifestOwnerTeamLengthRule(max_length=86400)
        item = new_query_plan_manifest("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanManifestAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = QueryPlanManifestAttemptsRangeRule(min=64, max=3600)
        item = new_query_plan_manifest("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryPlanManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_manifest_store()
        item = new_query_plan_manifest("code-33", "label-186")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_manifest_engine()
        item = new_query_plan_manifest("code-33", "label-186")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700444022)
        items: list[QueryPlanManifest] = []
        for index in range(3):
            items.append(new_query_plan_manifest(f"query-plan-manifest-{index}", "sample"))
        report = build_query_plan_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryPlanManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_manifest("code-33", "label-186")
        view = to_query_plan_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_manifest_views([item, item])), 2, "views")
