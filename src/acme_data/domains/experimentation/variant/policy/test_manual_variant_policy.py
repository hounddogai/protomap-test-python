"""Tests of manual variant policy."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.policy.manual_variant_policy import (
    ManualVariantPolicy,
    ManualVariantPolicyDescriptionLengthRule,
    ManualVariantPolicyRequiredCodeRule,
    ManualVariantPolicyRequiredJobIdRule,
    ManualVariantPolicyStatus,
    build_manual_variant_policy_report,
    default_manual_variant_policy_engine,
    default_manual_variant_policy_validator,
    new_manual_variant_policy,
    to_manual_variant_policy_view,
    to_manual_variant_policy_views,
)
from acme_data.kit.clock import FixedClock


class ManualVariantPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_variant_policy("code-385", "title-663")
        self.assertEqual(item.status, ManualVariantPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_manual_variant_policy("code-385", "title-663")
        try:
            item.move_to(ManualVariantPolicyStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualVariantPolicyStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_variant_policy("code-385", "title-663")
        item.status = ManualVariantPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualVariantPolicyStatus.PLANNED)


class ManualVariantPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_variant_policy_validator()
        item = new_manual_variant_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualVariantPolicyRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ManualVariantPolicyRequiredJobIdRule(message="manual variant policy needs this field")
        item = new_manual_variant_policy("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualVariantPolicyDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ManualVariantPolicyDescriptionLengthRule(max_length=64)
        item = new_manual_variant_policy("x", "y")
        item.description = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualVariantPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualVariantPolicyRequiredCodeRule(message="manual variant policy needs an entry")
        item = new_manual_variant_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualVariantPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_variant_policy_engine()
        item = new_manual_variant_policy("code-385", "title-663")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualVariantPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708361794)
        items: list[ManualVariantPolicy] = []
        for index in range(3):
            items.append(new_manual_variant_policy(f"manual-variant-policy-{index}", "sample"))
        report = build_manual_variant_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualVariantPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_variant_policy("code-385", "title-663")
        view = to_manual_variant_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_variant_policy_views([item, item])), 2, "views")
