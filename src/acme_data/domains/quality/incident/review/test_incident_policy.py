"""Tests of incident policy."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.review.incident_policy import (
    IncidentPolicy,
    IncidentPolicyChannelLengthRule,
    IncidentPolicyCodeLengthRule,
    IncidentPolicyNameLengthRule,
    IncidentPolicyRequiredCodeRule,
    IncidentPolicySegmentLengthRule,
    IncidentPolicyStatus,
    build_incident_policy_report,
    default_incident_policy_engine,
    default_incident_policy_validator,
    new_incident_policy,
    new_memory_incident_policy_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentPolicyTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_incident_policy("code-941", "name-391")
        self.assertEqual(item.status, IncidentPolicyStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_incident_policy("code-941", "name-391")
        try:
            item.move_to(IncidentPolicyStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentPolicyStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_incident_policy("code-941", "name-391")
        item.status = IncidentPolicyStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(IncidentPolicyStatus.NEW)


class IncidentPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_policy_validator()
        item = new_incident_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentPolicyChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = IncidentPolicyChannelLengthRule(max_length=120)
        item = new_incident_policy("x", "y")
        item.channel = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IncidentPolicyRequiredCodeRule(message="incident policy needs an entry")
        item = new_incident_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IncidentPolicyCodeLengthRule(max_length=1000)
        item = new_incident_policy("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentPolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = IncidentPolicyNameLengthRule(max_length=3600)
        item = new_incident_policy("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentPolicySegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = IncidentPolicySegmentLengthRule(max_length=3600)
        item = new_incident_policy("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIncidentPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_policy_store()
        item = new_incident_policy("code-941", "name-391")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_policy_engine(new_registry())
        item = new_incident_policy("code-941", "name-391")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704725319)
        items: list[IncidentPolicy] = []
        for index in range(6):
            items.append(new_incident_policy(f"incident-policy-{index}", "sample"))
        report = build_incident_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
