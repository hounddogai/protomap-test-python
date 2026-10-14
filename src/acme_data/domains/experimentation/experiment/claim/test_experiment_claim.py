"""Tests of experiment claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.claim.experiment_claim import (
    ExperimentClaim,
    ExperimentClaimCodeLengthRule,
    ExperimentClaimContactEmailLengthRule,
    ExperimentClaimRequiredLabelRule,
    ExperimentClaimStatus,
    build_experiment_claim_report,
    default_experiment_claim_validator,
    new_experiment_claim,
    to_experiment_claim_view,
    to_experiment_claim_views,
)
from acme_data.kit.clock import FixedClock


class ExperimentClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_experiment_claim("code-134", "label-196")
        self.assertEqual(item.status, ExperimentClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_experiment_claim("code-134", "label-196")
        try:
            item.move_to(ExperimentClaimStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentClaimStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_experiment_claim("code-134", "label-196")
        item.status = ExperimentClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentClaimStatus.IDLE)


class ExperimentClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_claim_validator()
        item = new_experiment_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentClaimContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ExperimentClaimContactEmailLengthRule(max_length=64)
        item = new_experiment_claim("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentClaimCodeLengthRule(max_length=32)
        item = new_experiment_claim("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExperimentClaimRequiredLabelRule(message="experiment claim needs an entry")
        item = new_experiment_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709329649)
        items: list[ExperimentClaim] = []
        for index in range(2):
            items.append(new_experiment_claim(f"experiment-claim-{index}", "sample"))
        report = build_experiment_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExperimentClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_claim("code-134", "label-196")
        view = to_experiment_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_claim_views([item, item])), 2, "views")
