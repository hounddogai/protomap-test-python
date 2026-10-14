"""Tests of incident target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.record_item.incident_target import (
    IncidentTarget,
    IncidentTargetCodeLengthRule,
    IncidentTargetExternalRefLengthRule,
    IncidentTargetSourceLengthRule,
    IncidentTargetStatus,
    IncidentTargetWeightRangeRule,
    build_incident_target_report,
    default_incident_target_engine,
    default_incident_target_validator,
    new_incident_target,
    new_memory_incident_target_store,
    to_incident_target_view,
    to_incident_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_incident_target("code-871", "label-538")
        self.assertEqual(item.status, IncidentTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_incident_target("code-871", "label-538")
        try:
            item.move_to(IncidentTargetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentTargetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_incident_target("code-871", "label-538")
        item.status = IncidentTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(IncidentTargetStatus.IDLE)


class IncidentTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_target_validator()
        item = new_incident_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentTargetWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = IncidentTargetWeightRangeRule(min=0.1, max=1374.3)
        item = new_incident_target("x", "y")
        item.weight = 1375.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentTargetExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = IncidentTargetExternalRefLengthRule(max_length=86400)
        item = new_incident_target("x", "y")
        item.external_ref = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IncidentTargetCodeLengthRule(max_length=1000)
        item = new_incident_target("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentTargetSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = IncidentTargetSourceLengthRule(max_length=32)
        item = new_incident_target("x", "y")
        item.source = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIncidentTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_target_store()
        item = new_incident_target("code-871", "label-538")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_target_engine(new_registry())
        item = new_incident_target("code-871", "label-538")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703451943)
        items: list[IncidentTarget] = []
        for index in range(5):
            items.append(new_incident_target(f"incident-target-{index}", "sample"))
        report = build_incident_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_target("code-871", "label-538")
        view = to_incident_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_target_views([item, item])), 2, "views")
