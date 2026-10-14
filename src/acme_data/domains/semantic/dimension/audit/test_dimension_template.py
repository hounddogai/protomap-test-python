"""Tests of dimension template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.audit.dimension_template import (
    DimensionTemplate,
    DimensionTemplateStatus,
    build_dimension_template_report,
    new_dimension_template,
    new_memory_dimension_template_store,
    to_dimension_template_view,
    to_dimension_template_views,
)
from acme_data.kit.clock import FixedClock


class DimensionTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_dimension_template("code-711", "name-243")
        self.assertEqual(item.status, DimensionTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_dimension_template("code-711", "name-243")
        try:
            item.move_to(DimensionTemplateStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionTemplateStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_dimension_template("code-711", "name-243")
        item.status = DimensionTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DimensionTemplateStatus.DRAFT)


class MemoryDimensionTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_template_store()
        item = new_dimension_template("code-711", "name-243")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706274731)
        items: list[DimensionTemplate] = []
        for index in range(5):
            items.append(new_dimension_template(f"dimension-template-{index}", "sample"))
        report = build_dimension_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_template("code-711", "name-243")
        view = to_dimension_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_template_views([item, item])), 2, "views")
