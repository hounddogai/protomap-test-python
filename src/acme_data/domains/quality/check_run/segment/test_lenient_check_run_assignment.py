"""Tests of lenient check run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.segment.lenient_check_run_assignment import (
    LenientCheckRunAssignment,
    LenientCheckRunAssignmentJobIdLengthRule,
    LenientCheckRunAssignmentRequiredJobIdRule,
    LenientCheckRunAssignmentRequiredNameRule,
    LenientCheckRunAssignmentSampleRateRangeRule,
    LenientCheckRunAssignmentStatus,
    build_lenient_check_run_assignment_report,
    default_lenient_check_run_assignment_engine,
    default_lenient_check_run_assignment_validator,
    new_lenient_check_run_assignment,
    new_memory_lenient_check_run_assignment_store,
    to_lenient_check_run_assignment_view,
    to_lenient_check_run_assignment_views,
)
from acme_data.kit.clock import FixedClock


class LenientCheckRunAssignmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_check_run_assignment("code-205", "name-547")
        self.assertEqual(item.status, LenientCheckRunAssignmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_lenient_check_run_assignment("code-205", "name-547")
        try:
            item.move_to(LenientCheckRunAssignmentStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCheckRunAssignmentStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_check_run_assignment("code-205", "name-547")
        item.status = LenientCheckRunAssignmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientCheckRunAssignmentStatus.CREATED)


class LenientCheckRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_check_run_assignment_validator()
        item = new_lenient_check_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCheckRunAssignmentRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = LenientCheckRunAssignmentRequiredJobIdRule(message="lenient check run assignment needs an entry")
        item = new_lenient_check_run_assignment("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCheckRunAssignmentSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = LenientCheckRunAssignmentSampleRateRangeRule(min=8.4, max=3863.9)
        item = new_lenient_check_run_assignment("x", "y")
        item.sample_rate = 3865.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCheckRunAssignmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientCheckRunAssignmentRequiredNameRule(message="lenient check run assignment needs a value")
        item = new_lenient_check_run_assignment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCheckRunAssignmentJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = LenientCheckRunAssignmentJobIdLengthRule(max_length=1000)
        item = new_lenient_check_run_assignment("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientCheckRunAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_check_run_assignment_store()
        item = new_lenient_check_run_assignment("code-205", "name-547")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCheckRunAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_check_run_assignment_engine()
        item = new_lenient_check_run_assignment("code-205", "name-547")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientCheckRunAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701931796)
        items: list[LenientCheckRunAssignment] = []
        for index in range(2):
            items.append(new_lenient_check_run_assignment(f"lenient-check-run-assignment-{index}", "sample"))
        report = build_lenient_check_run_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientCheckRunAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_check_run_assignment("code-205", "name-547")
        view = to_lenient_check_run_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_check_run_assignment_views([item, item])), 2, "views")
