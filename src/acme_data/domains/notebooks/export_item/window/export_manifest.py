"""Export manifests: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.rollup.notebook_draft import normalize_notebook_draft_code
from acme_data.domains.notebooks.notebook.rollup.notebook_score import NotebookScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ExportManifestStatus(StrEnum):
    """Where a export manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExportManifest:
    """One export manifest, with what the planners need to act on it."""

    code: str
    name: str
    attempts: int
    model_id: str
    approved: bool
    status: ExportManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExportManifestStatus) -> bool:
        match self.status:
            case ExportManifestStatus.PROPOSED:
                return next_ == ExportManifestStatus.APPROVED
            case ExportManifestStatus.APPROVED:
                return next_ == ExportManifestStatus.REJECTED
            case ExportManifestStatus.REJECTED:
                return next_ == ExportManifestStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExportManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> ExportManifest:
        return ExportManifest(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            model_id=self.model_id,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_export_manifest(code: str, name: str) -> ExportManifest:
    """Starts a export manifest in status proposed."""
    return ExportManifest(
        code=code,
        name=name,
        attempts=0,
        model_id="",
        approved=False,
        status=ExportManifestStatus.PROPOSED,
    )


class ExportManifestStore(Protocol):
    """Keeps export manifests by code."""

    def find(self, code: str) -> ExportManifest | None: ...

    def save(self, item: ExportManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportManifest]: ...


@dataclass
class MemoryExportManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportManifest]
    order: list[str]

    def find(self, code: str) -> ExportManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportManifest) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ExportManifest]:
        out: list[ExportManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_manifest_store() -> ExportManifestStore:
    return MemoryExportManifestStore(items={}, order=[])


@dataclass
class CachedExportManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportManifestStore
    entries: dict[str, ExportManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportManifest]:
        return self.inner.list()


def new_cached_export_manifest_store(
    inner: MemoryExportManifestStore,
    ttl: int,
    clock: Clock,
) -> ExportManifestStore:
    return CachedExportManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportManifestQuery:
    """Selects export manifests. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportManifest]) -> list[ExportManifest]:
        matched: list[ExportManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_manifests(store: ExportManifestStore, query: ExportManifestQuery) -> list[ExportManifest]:
    return query.apply(store.list())


@dataclass
class ExportManifestView:
    """How screens and exports show a export manifest."""

    code: str
    name: str
    attempts_text: str
    model_id_text: str
    approved_text: str
    status_label: str


def to_export_manifest_view(item: ExportManifest) -> ExportManifestView:
    return ExportManifestView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 40),
        attempts_text=str(item.attempts),
        model_id_text=item.model_id,
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_export_manifest_views(items: list[ExportManifest]) -> list[ExportManifestView]:
    views: list[ExportManifestView] = []
    for item in items:
        views.append(to_export_manifest_view(item))
    return views


def sum_export_manifest_view(view: ExportManifestView) -> float:
    parsed_attempts = int(view.attempts_text)
    return float(parsed_attempts)


def normalize_export_manifest_code(code: str) -> str:
    """Puts a export manifest code in its canonical EM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EM-"):
        return clean
    return f"EM-{clean.replace(' ', '-')}"


def export_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_export_manifest(score: float) -> str:
    """Names the band a export manifest score falls in."""
    if score < 40.0:
        return "high"
    if score < 65.8:
        return "ok"
    if score < 81.5:
        return "low"
    return "watch"


def export_manifest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_notebook_scores_for_manifest(items: list[NotebookScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_export_manifests_from_score(items: list[NotebookScore]) -> list[ExportManifest]:
    out: list[ExportManifest] = []
    for item in items:
        derived = new_export_manifest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_export_manifest(item: ExportManifest) -> str:
    return normalize_notebook_draft_code(item.code)
