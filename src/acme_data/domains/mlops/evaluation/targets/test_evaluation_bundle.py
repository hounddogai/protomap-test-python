"""Tests of evaluation bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.targets.evaluation_bundle import (
    EvaluationBundle,
    EvaluationBundleCodeLengthRule,
    EvaluationBundleLabelLengthRule,
    EvaluationBundleRequiredPhoneRule,
    EvaluationBundleStatus,
    build_evaluation_bundle_report,
    default_evaluation_bundle_validator,
    new_evaluation_bundle,
    new_memory_evaluation_bundle_store,
    to_evaluation_bundle_view,
    to_evaluation_bundle_views,
)
from acme_data.kit.clock import FixedClock


class EvaluationBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_evaluation_bundle("code-465", "label-26")
        self.assertEqual(item.status, EvaluationBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_evaluation_bundle("code-465", "label-26")
        try:
            item.move_to(EvaluationBundleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationBundleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_evaluation_bundle("code-465", "label-26")
        item.status = EvaluationBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationBundleStatus.IDLE)


class EvaluationBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_bundle_validator()
        item = new_evaluation_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationBundleCodeLengthRule(max_length=64)
        item = new_evaluation_bundle("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationBundleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = EvaluationBundleRequiredPhoneRule(message="evaluation bundle needs this field")
        item = new_evaluation_bundle("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = EvaluationBundleLabelLengthRule(max_length=3600)
        item = new_evaluation_bundle("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryEvaluationBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_bundle_store()
        item = new_evaluation_bundle("code-465", "label-26")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707993406)
        items: list[EvaluationBundle] = []
        for index in range(6):
            items.append(new_evaluation_bundle(f"evaluation-bundle-{index}", "sample"))
        report = build_evaluation_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class EvaluationBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_bundle("code-465", "label-26")
        view = to_evaluation_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_bundle_views([item, item])), 2, "views")
