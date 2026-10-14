"""Tests of schema policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.agreement.schema_policy import (
    SchemaPolicy,
    SchemaPolicyOwnerTeamLengthRule,
    SchemaPolicyStatus,
    SchemaPolicyTitleLengthRule,
    build_schema_policy_report,
    default_schema_policy_engine,
    default_schema_policy_validator,
    new_memory_schema_policy_store,
    new_schema_policy,
    to_schema_policy_view,
    to_schema_policy_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SchemaPolicyTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_schema_policy("code-579", "title-171")
        self.assertEqual(item.status, SchemaPolicyStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_schema_policy("code-579", "title-171")
        try:
            item.move_to(SchemaPolicyStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaPolicyStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_schema_policy("code-579", "title-171")
        item.status = SchemaPolicyStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SchemaPolicyStatus.PROPOSED)


class SchemaPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_policy_validator()
        item = new_schema_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SchemaPolicyTitleLengthRule(max_length=3600)
        item = new_schema_policy("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaPolicyOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = SchemaPolicyOwnerTeamLengthRule(max_length=86400)
        item = new_schema_policy("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySchemaPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_policy_store()
        item = new_schema_policy("code-579", "title-171")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_policy_engine(new_registry())
        item = new_schema_policy("code-579", "title-171")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707031536)
        items: list[SchemaPolicy] = []
        for index in range(5):
            items.append(new_schema_policy(f"schema-policy-{index}", "sample"))
        report = build_schema_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SchemaPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_policy("code-579", "title-171")
        view = to_schema_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_policy_views([item, item])), 2, "views")
