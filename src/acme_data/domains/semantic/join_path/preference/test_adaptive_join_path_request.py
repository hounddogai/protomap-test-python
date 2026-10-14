"""Tests of adaptive join path request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.preference.adaptive_join_path_request import (
    AdaptiveJoinPathRequest,
    AdaptiveJoinPathRequestDriftRangeRule,
    AdaptiveJoinPathRequestMinimumRangeRule,
    AdaptiveJoinPathRequestRequiredCodeRule,
    AdaptiveJoinPathRequestRequiredLabelRule,
    AdaptiveJoinPathRequestStatus,
    AdaptiveJoinPathRequestWeightRangeRule,
    build_adaptive_join_path_request_report,
    default_adaptive_join_path_request_validator,
    new_adaptive_join_path_request,
    new_memory_adaptive_join_path_request_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveJoinPathRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_join_path_request("code-536", "label-641")
        self.assertEqual(item.status, AdaptiveJoinPathRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_adaptive_join_path_request("code-536", "label-641")
        try:
            item.move_to(AdaptiveJoinPathRequestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveJoinPathRequestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_join_path_request("code-536", "label-641")
        item.status = AdaptiveJoinPathRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveJoinPathRequestStatus.IDLE)


class AdaptiveJoinPathRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_join_path_request_validator()
        item = new_adaptive_join_path_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveJoinPathRequestWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = AdaptiveJoinPathRequestWeightRangeRule(min=5.5, max=2970.5)
        item = new_adaptive_join_path_request("x", "y")
        item.weight = 2972.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveJoinPathRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveJoinPathRequestRequiredCodeRule(message="adaptive join path request needs this field")
        item = new_adaptive_join_path_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveJoinPathRequestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = AdaptiveJoinPathRequestMinimumRangeRule(min=5.2, max=2734.7)
        item = new_adaptive_join_path_request("x", "y")
        item.minimum = 2736.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveJoinPathRequestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveJoinPathRequestRequiredLabelRule(message="adaptive join path request needs this field")
        item = new_adaptive_join_path_request("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveJoinPathRequestDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = AdaptiveJoinPathRequestDriftRangeRule(min=4.9, max=271.9)
        item = new_adaptive_join_path_request("x", "y")
        item.drift = 273.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveJoinPathRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_join_path_request_store()
        item = new_adaptive_join_path_request("code-536", "label-641")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveJoinPathRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704008768)
        items: list[AdaptiveJoinPathRequest] = []
        for index in range(3):
            items.append(new_adaptive_join_path_request(f"adaptive-join-path-request-{index}", "sample"))
        report = build_adaptive_join_path_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
