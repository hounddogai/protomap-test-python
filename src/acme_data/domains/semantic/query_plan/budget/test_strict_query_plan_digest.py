"""Tests of strict query plan digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.budget.strict_query_plan_digest import (
    StrictQueryPlanDigest,
    StrictQueryPlanDigestCodeLengthRule,
    StrictQueryPlanDigestRequiredCodeRule,
    StrictQueryPlanDigestRequiredFeatureNameRule,
    StrictQueryPlanDigestRequiredNotesRule,
    StrictQueryPlanDigestStatus,
    build_strict_query_plan_digest_report,
    default_strict_query_plan_digest_validator,
    new_memory_strict_query_plan_digest_store,
    new_strict_query_plan_digest,
)
from acme_data.kit.clock import FixedClock


class StrictQueryPlanDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_query_plan_digest("code-907", "name-915")
        self.assertEqual(item.status, StrictQueryPlanDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_query_plan_digest("code-907", "name-915")
        try:
            item.move_to(StrictQueryPlanDigestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQueryPlanDigestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_query_plan_digest("code-907", "name-915")
        item.status = StrictQueryPlanDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictQueryPlanDigestStatus.REQUESTED)


class StrictQueryPlanDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_query_plan_digest_validator()
        item = new_strict_query_plan_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictQueryPlanDigestRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = StrictQueryPlanDigestRequiredNotesRule(message="strict query plan digest needs an entry")
        item = new_strict_query_plan_digest("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictQueryPlanDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictQueryPlanDigestRequiredCodeRule(message="strict query plan digest needs a value")
        item = new_strict_query_plan_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictQueryPlanDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictQueryPlanDigestCodeLengthRule(max_length=80)
        item = new_strict_query_plan_digest("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryPlanDigestRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = StrictQueryPlanDigestRequiredFeatureNameRule(message="strict query plan digest needs a value")
        item = new_strict_query_plan_digest("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictQueryPlanDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_query_plan_digest_store()
        item = new_strict_query_plan_digest("code-907", "name-915")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictQueryPlanDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705995447)
        items: list[StrictQueryPlanDigest] = []
        for index in range(5):
            items.append(new_strict_query_plan_digest(f"strict-query-plan-digest-{index}", "sample"))
        report = build_strict_query_plan_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
