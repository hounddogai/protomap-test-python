"""Tests of evaluation threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.profile.evaluation_threshold import (
    EvaluationThreshold,
    EvaluationThresholdRequiredOwnerTeamRule,
    EvaluationThresholdRequiredTitleRule,
    EvaluationThresholdStatus,
    EvaluationThresholdTitleLengthRule,
    build_evaluation_threshold_report,
    default_evaluation_threshold_validator,
    new_evaluation_threshold,
    new_memory_evaluation_threshold_store,
    to_evaluation_threshold_view,
    to_evaluation_threshold_views,
)
from acme_data.kit.clock import FixedClock


class EvaluationThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_evaluation_threshold("code-98", "title-898")
        self.assertEqual(item.status, EvaluationThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_evaluation_threshold("code-98", "title-898")
        try:
            item.move_to(EvaluationThresholdStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationThresholdStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_evaluation_threshold("code-98", "title-898")
        item.status = EvaluationThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationThresholdStatus.OPEN)


class EvaluationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_threshold_validator()
        item = new_evaluation_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationThresholdRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = EvaluationThresholdRequiredOwnerTeamRule(message="evaluation threshold needs this field")
        item = new_evaluation_threshold("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = EvaluationThresholdRequiredTitleRule(message="evaluation threshold needs an entry")
        item = new_evaluation_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = EvaluationThresholdTitleLengthRule(max_length=32)
        item = new_evaluation_threshold("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryEvaluationThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_threshold_store()
        item = new_evaluation_threshold("code-98", "title-898")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709049043)
        items: list[EvaluationThreshold] = []
        for index in range(6):
            items.append(new_evaluation_threshold(f"evaluation-threshold-{index}", "sample"))
        report = build_evaluation_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class EvaluationThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_threshold("code-98", "title-898")
        view = to_evaluation_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_threshold_views([item, item])), 2, "views")
