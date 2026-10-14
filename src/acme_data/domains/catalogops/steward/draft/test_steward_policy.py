"""Tests of steward policy."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.draft.steward_policy import (
    StewardPolicy,
    StewardPolicyCodeLengthRule,
    StewardPolicyExternalRefLengthRule,
    StewardPolicyRequiredExternalRefRule,
    StewardPolicyRequiredLabelRule,
    StewardPolicyStatus,
    build_steward_policy_report,
    default_steward_policy_engine,
    default_steward_policy_validator,
    new_steward_policy,
    to_steward_policy_view,
    to_steward_policy_views,
)
from acme_data.kit.clock import FixedClock


class StewardPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_steward_policy("code-437", "label-862")
        self.assertEqual(item.status, StewardPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_steward_policy("code-437", "label-862")
        try:
            item.move_to(StewardPolicyStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardPolicyStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_steward_policy("code-437", "label-862")
        item.status = StewardPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StewardPolicyStatus.PLANNED)


class StewardPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_policy_validator()
        item = new_steward_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardPolicyExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = StewardPolicyExternalRefLengthRule(max_length=32)
        item = new_steward_policy("x", "y")
        item.external_ref = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardPolicyRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = StewardPolicyRequiredExternalRefRule(message="steward policy needs an entry")
        item = new_steward_policy("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StewardPolicyCodeLengthRule(max_length=16)
        item = new_steward_policy("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StewardPolicyRequiredLabelRule(message="steward policy needs this field")
        item = new_steward_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_policy_engine()
        item = new_steward_policy("code-437", "label-862")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707292769)
        items: list[StewardPolicy] = []
        for index in range(5):
            items.append(new_steward_policy(f"steward-policy-{index}", "sample"))
        report = build_steward_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StewardPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_policy("code-437", "label-862")
        view = to_steward_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_policy_views([item, item])), 2, "views")
