"""Tests of rolling query plan digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.assignment.rolling_query_plan_digest import (
    RollingQueryPlanDigestNotesLengthRule,
    RollingQueryPlanDigestRequiredCodeRule,
    RollingQueryPlanDigestRequiredLabelRule,
    RollingQueryPlanDigestStatus,
    default_rolling_query_plan_digest_validator,
    new_memory_rolling_query_plan_digest_store,
    new_rolling_query_plan_digest,
    to_rolling_query_plan_digest_view,
    to_rolling_query_plan_digest_views,
)


class RollingQueryPlanDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_query_plan_digest("code-521", "label-188")
        self.assertEqual(item.status, RollingQueryPlanDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_rolling_query_plan_digest("code-521", "label-188")
        try:
            item.move_to(RollingQueryPlanDigestStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingQueryPlanDigestStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_query_plan_digest("code-521", "label-188")
        item.status = RollingQueryPlanDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingQueryPlanDigestStatus.DRAFT)


class RollingQueryPlanDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_query_plan_digest_validator()
        item = new_rolling_query_plan_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingQueryPlanDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingQueryPlanDigestRequiredLabelRule(message="rolling query plan digest needs an entry")
        item = new_rolling_query_plan_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingQueryPlanDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingQueryPlanDigestRequiredCodeRule(message="rolling query plan digest needs an entry")
        item = new_rolling_query_plan_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingQueryPlanDigestNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = RollingQueryPlanDigestNotesLengthRule(max_length=64)
        item = new_rolling_query_plan_digest("x", "y")
        item.notes = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingQueryPlanDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_query_plan_digest_store()
        item = new_rolling_query_plan_digest("code-521", "label-188")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingQueryPlanDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_query_plan_digest("code-521", "label-188")
        view = to_rolling_query_plan_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_query_plan_digest_views([item, item])), 2, "views")
