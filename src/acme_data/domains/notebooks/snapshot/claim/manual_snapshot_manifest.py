"""Manual snapshot manifests: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.tier.batched_export_snapshot import BatchedExportSnapshot
from acme_data.domains.notebooks.export_item.tier.regional_export_group import normalize_regional_export_group_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ManualSnapshotManifestStatus(StrEnum):
    """Where a manual snapshot manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualSnapshotManifest:
    """A manual snapshot manifest. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    tags: list[str]
    ceiling: float
    model_id: str
    status: ManualSnapshotManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSnapshotManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualSnapshotManifestStatus) -> bool:
        match self.status:
            case ManualSnapshotManifestStatus.NEW:
                match next_:
                    case ManualSnapshotManifestStatus.RUNNING:
                        return True
                return False
            case ManualSnapshotManifestStatus.QUEUED:
                return next_ == ManualSnapshotManifestStatus.FAILED
            case ManualSnapshotManifestStatus.RUNNING:
                match next_:
                    case ManualSnapshotManifestStatus.DONE:
                        return True
                return False
            case ManualSnapshotManifestStatus.DONE:
                match next_:
                    case ManualSnapshotManifestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualSnapshotManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual snapshot manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> ManualSnapshotManifest:
        return ManualSnapshotManifest(
            code=self.code,
            name=self.name,
            approved=self.approved,
            tags=self.tags,
            ceiling=self.ceiling,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_snapshot_manifest(code: str, name: str) -> ManualSnapshotManifest:
    """Starts a manual snapshot manifest in status new."""
    return ManualSnapshotManifest(
        code=code,
        name=name,
        approved=False,
        tags=[],
        ceiling=0.0,
        model_id="",
        status=ManualSnapshotManifestStatus.NEW,
    )


class ManualSnapshotManifestRule(Protocol):
    """A rule a manual snapshot manifest must pass. Check returns its problems, or none."""

    def check(self, item: ManualSnapshotManifest) -> list[str]: ...


@dataclass
class ManualSnapshotManifestRequiredModelIdRule:
    message: str

    def check(self, item: ManualSnapshotManifest) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSnapshotManifestCodePrefixRule:
    prefix: str

    def check(self, item: ManualSnapshotManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualSnapshotManifestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualSnapshotManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class ManualSnapshotManifestCodeLengthRule:
    max_length: int

    def check(self, item: ManualSnapshotManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualSnapshotManifestTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ManualSnapshotManifest) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ManualSnapshotManifestRequiredNameRule:
    message: str

    def check(self, item: ManualSnapshotManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSnapshotManifestValidator:
    """Runs every rule of a manual snapshot manifest."""

    rules: list[ManualSnapshotManifestRule]

    def validate(self, item: ManualSnapshotManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualSnapshotManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualSnapshotManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_snapshot_manifest_validator() -> ManualSnapshotManifestValidator:
    return ManualSnapshotManifestValidator(
        rules=[ManualSnapshotManifestRequiredModelIdRule(message="manual snapshot manifest needs this field"), ManualSnapshotManifestCodePrefixRule(prefix="ACM"), ManualSnapshotManifestAllowedCodeRule(allowed=[]), ManualSnapshotManifestCodeLengthRule(max_length=32), ManualSnapshotManifestTagsLimitRule(max_count=120, banned=["scheduled"]), ManualSnapshotManifestRequiredNameRule(message="manual snapshot manifest needs this field")],
    )


class ManualSnapshotManifestStore(Protocol):
    """Keeps manual snapshot manifests by code."""

    def find(self, code: str) -> ManualSnapshotManifest | None: ...

    def save(self, item: ManualSnapshotManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualSnapshotManifest]: ...


@dataclass
class MemoryManualSnapshotManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualSnapshotManifest]
    order: list[str]

    def find(self, code: str) -> ManualSnapshotManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualSnapshotManifest) -> None:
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

    def list(self) -> list[ManualSnapshotManifest]:
        out: list[ManualSnapshotManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_snapshot_manifest_store() -> ManualSnapshotManifestStore:
    return MemoryManualSnapshotManifestStore(items={}, order=[])


@dataclass
class CachedManualSnapshotManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualSnapshotManifestStore
    entries: dict[str, ManualSnapshotManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualSnapshotManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualSnapshotManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualSnapshotManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualSnapshotManifest]:
        return self.inner.list()


def new_cached_manual_snapshot_manifest_store(
    inner: MemoryManualSnapshotManifestStore,
    ttl: int,
    clock: Clock,
) -> ManualSnapshotManifestStore:
    return CachedManualSnapshotManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualSnapshotManifestQuery:
    """Selects manual snapshot manifests. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualSnapshotManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualSnapshotManifest]) -> list[ManualSnapshotManifest]:
        matched: list[ManualSnapshotManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_snapshot_manifests(
    store: ManualSnapshotManifestStore,
    query: ManualSnapshotManifestQuery,
) -> list[ManualSnapshotManifest]:
    return query.apply(store.list())


class ManualSnapshotManifestFactor(Protocol):
    """One step of the manual snapshot manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualSnapshotManifest, value: float) -> float: ...


@dataclass
class RoundingManualSnapshotManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualSnapshotManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualSnapshotManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualSnapshotManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameManualSnapshotManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualSnapshotManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualSnapshotManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualSnapshotManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualSnapshotManifestEngine:
    """Runs the manual snapshot manifest steps in order and keeps a trace of each."""

    steps: list[ManualSnapshotManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualSnapshotManifest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualSnapshotManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_snapshot_manifest_engine(flags: Registry) -> ManualSnapshotManifestEngine:
    return ManualSnapshotManifestEngine(
        steps=[RoundingManualSnapshotManifestAdjuster(step=0.05), MinimumManualSnapshotManifestAdjuster(minimum=25.1), NameManualSnapshotManifestAdjuster(factors={"north": 1.05}), FlaggedManualSnapshotManifestAdjuster(flags=flags, flag="manual-snapshot-manifest-capped", percent=0.5)],
        trace=[],
        floor=3.5,
        ceiling=20992.9,
    )


@dataclass
class ManualSnapshotManifestView:
    """How screens and exports show a manual snapshot manifest."""

    code: str
    name_text: str
    approved: str
    ceiling: str
    model_id_text: str
    status_label: str


def to_manual_snapshot_manifest_view(item: ManualSnapshotManifest) -> ManualSnapshotManifestView:
    return ManualSnapshotManifestView(
        code=item.code,
        name_text=item.name,
        approved=f"{item.approved}",
        ceiling=format(item.ceiling, ".2f"),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_manual_snapshot_manifest_views(items: list[ManualSnapshotManifest]) -> list[ManualSnapshotManifestView]:
    views: list[ManualSnapshotManifestView] = []
    for item in items:
        views.append(to_manual_snapshot_manifest_view(item))
    return views


def sum_manual_snapshot_manifest_view(view: ManualSnapshotManifestView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class ManualSnapshotManifestDesk:
    """Moves manual snapshot manifests through their life cycle and keeps a journal of what it did."""

    store: ManualSnapshotManifestStore
    validator: ManualSnapshotManifestValidator
    clock: Clock
    journal: list[str]
    engine: ManualSnapshotManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual snapshot manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualSnapshotManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual snapshot manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualSnapshotManifestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual snapshot manifest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_snapshot_manifest_desk(
    store: ManualSnapshotManifestStore,
    clock: Clock,
    flags: Registry,
) -> ManualSnapshotManifestDesk:
    return ManualSnapshotManifestDesk(
        store=store,
        validator=default_manual_snapshot_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_snapshot_manifest_engine(flags),
    )


def merge_manual_snapshot_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_snapshot_manifest_code(code: str) -> str:
    """Puts a manual snapshot manifest code in its canonical MSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MSM-"):
        return clean
    return f"MSM-{clean.replace(' ', '-')}"


def manual_snapshot_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6877.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6877.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_export_snapshots_for_manifest(items: list[BatchedExportSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_manual_snapshot_manifests_from_snapshot(
    items: list[BatchedExportSnapshot],
) -> list[ManualSnapshotManifest]:
    out: list[ManualSnapshotManifest] = []
    for item in items:
        derived = new_manual_snapshot_manifest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_manual_snapshot_manifest(item: ManualSnapshotManifest) -> str:
    return normalize_regional_export_group_code(item.code)
