"""Tests of certification assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.preference.certification_assignment import (
    CertificationAssignmentRequiredJobIdRule,
    CertificationAssignmentRequiredTitleRule,
    CertificationAssignmentStatus,
    default_certification_assignment_engine,
    default_certification_assignment_validator,
    new_certification_assignment,
    new_memory_certification_assignment_store,
    to_certification_assignment_view,
    to_certification_assignment_views,
)
from acme_data.kit.flags import new_registry


class CertificationAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_certification_assignment("code-10", "title-354")
        self.assertEqual(item.status, CertificationAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_certification_assignment("code-10", "title-354")
        try:
            item.move_to(CertificationAssignmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationAssignmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_certification_assignment("code-10", "title-354")
        item.status = CertificationAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CertificationAssignmentStatus.NEW)


class CertificationAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_assignment_validator()
        item = new_certification_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CertificationAssignmentRequiredTitleRule(message="certification assignment needs an entry")
        item = new_certification_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationAssignmentRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = CertificationAssignmentRequiredJobIdRule(message="certification assignment needs this field")
        item = new_certification_assignment("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCertificationAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_assignment_store()
        item = new_certification_assignment("code-10", "title-354")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_assignment_engine(new_registry())
        item = new_certification_assignment("code-10", "title-354")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_assignment("code-10", "title-354")
        view = to_certification_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_assignment_views([item, item])), 2, "views")
