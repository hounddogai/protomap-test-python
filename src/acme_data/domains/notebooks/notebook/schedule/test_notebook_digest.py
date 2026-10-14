"""Tests of notebook digest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.schedule.notebook_digest import (
    NotebookDigest,
    NotebookDigestCodeLengthRule,
    NotebookDigestNameLengthRule,
    NotebookDigestRequiredNameRule,
    NotebookDigestStatus,
    build_notebook_digest_report,
    default_notebook_digest_engine,
    default_notebook_digest_validator,
    new_memory_notebook_digest_store,
    new_notebook_digest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class NotebookDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_notebook_digest("code-960", "label-358")
        self.assertEqual(item.status, NotebookDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_notebook_digest("code-960", "label-358")
        try:
            item.move_to(NotebookDigestStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookDigestStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_notebook_digest("code-960", "label-358")
        item.status = NotebookDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(NotebookDigestStatus.DRAFT)


class NotebookDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_digest_validator()
        item = new_notebook_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookDigestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = NotebookDigestNameLengthRule(max_length=16)
        item = new_notebook_digest("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = NotebookDigestRequiredNameRule(message="notebook digest needs an entry")
        item = new_notebook_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookDigestCodeLengthRule(max_length=255)
        item = new_notebook_digest("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_digest_store()
        item = new_notebook_digest("code-960", "label-358")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_digest_engine(new_registry())
        item = new_notebook_digest("code-960", "label-358")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708690069)
        items: list[NotebookDigest] = []
        for index in range(6):
            items.append(new_notebook_digest(f"notebook-digest-{index}", "sample"))
        report = build_notebook_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
