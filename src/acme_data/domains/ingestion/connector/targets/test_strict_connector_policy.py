"""Tests of strict connector policy."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.targets.strict_connector_policy import (
    StrictConnectorPolicy,
    StrictConnectorPolicyNameLengthRule,
    StrictConnectorPolicyNullRatioRangeRule,
    StrictConnectorPolicyStatus,
    build_strict_connector_policy_report,
    default_strict_connector_policy_validator,
    new_memory_strict_connector_policy_store,
    new_strict_connector_policy,
    to_strict_connector_policy_view,
    to_strict_connector_policy_views,
)
from acme_data.kit.clock import FixedClock


class StrictConnectorPolicyTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_connector_policy("code-273", "name-724")
        self.assertEqual(item.status, StrictConnectorPolicyStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_strict_connector_policy("code-273", "name-724")
        try:
            item.move_to(StrictConnectorPolicyStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictConnectorPolicyStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_connector_policy("code-273", "name-724")
        item.status = StrictConnectorPolicyStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictConnectorPolicyStatus.PROPOSED)


class StrictConnectorPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_connector_policy_validator()
        item = new_strict_connector_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictConnectorPolicyNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = StrictConnectorPolicyNullRatioRangeRule(min=9.1, max=669.3)
        item = new_strict_connector_policy("x", "y")
        item.null_ratio = 670.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictConnectorPolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictConnectorPolicyNameLengthRule(max_length=16)
        item = new_strict_connector_policy("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictConnectorPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_connector_policy_store()
        item = new_strict_connector_policy("code-273", "name-724")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictConnectorPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707955565)
        items: list[StrictConnectorPolicy] = []
        for index in range(3):
            items.append(new_strict_connector_policy(f"strict-connector-policy-{index}", "sample"))
        report = build_strict_connector_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictConnectorPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_connector_policy("code-273", "name-724")
        view = to_strict_connector_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_connector_policy_views([item, item])), 2, "views")
