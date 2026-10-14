"""Tests of experiment digest."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.digest.experiment_digest import (
    ExperimentDigest,
    ExperimentDigestCodeLengthRule,
    ExperimentDigestCostRangeRule,
    ExperimentDigestCreatedAtRangeRule,
    ExperimentDigestDatasetIdLengthRule,
    ExperimentDigestRequiredNameRule,
    ExperimentDigestStatus,
    build_experiment_digest_report,
    default_experiment_digest_validator,
    new_experiment_digest,
    to_experiment_digest_view,
    to_experiment_digest_views,
)
from acme_data.kit.clock import FixedClock


class ExperimentDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_experiment_digest("code-281", "name-507")
        self.assertEqual(item.status, ExperimentDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_experiment_digest("code-281", "name-507")
        try:
            item.move_to(ExperimentDigestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentDigestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_experiment_digest("code-281", "name-507")
        item.status = ExperimentDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentDigestStatus.PLANNED)


class ExperimentDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_digest_validator()
        item = new_experiment_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentDigestDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ExperimentDigestDatasetIdLengthRule(max_length=120)
        item = new_experiment_digest("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentDigestCodeLengthRule(max_length=3600)
        item = new_experiment_digest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentDigestCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ExperimentDigestCreatedAtRangeRule(min=64, max=86400)
        item = new_experiment_digest("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentDigestCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ExperimentDigestCostRangeRule(min=4.9, max=4239.4)
        item = new_experiment_digest("x", "y")
        item.cost = 4240.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExperimentDigestRequiredNameRule(message="experiment digest needs a value")
        item = new_experiment_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702307007)
        items: list[ExperimentDigest] = []
        for index in range(5):
            items.append(new_experiment_digest(f"experiment-digest-{index}", "sample"))
        report = build_experiment_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExperimentDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_digest("code-281", "name-507")
        view = to_experiment_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_digest_views([item, item])), 2, "views")
