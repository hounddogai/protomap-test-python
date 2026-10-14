"""Legacy variant manifests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyVariantManifestStatus(StrEnum):
    """Where a legacy variant manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyVariantManifest:
    """The record of a legacy variant manifest and its current status."""

    code: str
    title: str
    version: int
    dataset_id: str
    owner_team: str
    batch_size: int
    revision: int
    rate: float
    unit: str
    model_id: str
    status: LegacyVariantManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyVariantManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyVariantManifestStatus) -> bool:
        match self.status:
            case LegacyVariantManifestStatus.IDLE:
                match next_:
                    case LegacyVariantManifestStatus.WARMING | LegacyVariantManifestStatus.DRAINING:
                        return True
                return False
            case LegacyVariantManifestStatus.WARMING:
                match next_:
                    case LegacyVariantManifestStatus.READY | LegacyVariantManifestStatus.DRAINING:
                        return True
                return False
            case LegacyVariantManifestStatus.READY:
                return next_ == LegacyVariantManifestStatus.STOPPED
            case LegacyVariantManifestStatus.DRAINING:
                match next_:
                    case LegacyVariantManifestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyVariantManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy variant manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'legacy variant manifest'} {self.code}"

    def effective_total(self) -> float:
        return round(self.rate * float(self.batch_size), 2)

    def copy(self) -> LegacyVariantManifest:
        return LegacyVariantManifest(
            code=self.code,
            title=self.title,
            version=self.version,
            dataset_id=self.dataset_id,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            revision=self.revision,
            rate=self.rate,
            unit=self.unit,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_variant_manifest(code: str, title: str) -> LegacyVariantManifest:
    """Starts a legacy variant manifest in status idle."""
    return LegacyVariantManifest(
        code=code,
        title=title,
        version=0,
        dataset_id="",
        owner_team="",
        batch_size=0,
        revision=0,
        rate=0.0,
        unit="",
        model_id="",
        status=LegacyVariantManifestStatus.IDLE,
    )


class LegacyVariantManifestRule(Protocol):
    """A rule a legacy variant manifest must pass. Check returns its problems, or none."""

    def check(self, item: LegacyVariantManifest) -> list[str]: ...


@dataclass
class LegacyVariantManifestBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: LegacyVariantManifest) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyVariantManifestRequiredOwnerTeamRule:
    message: str

    def check(self, item: LegacyVariantManifest) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyVariantManifestRequiredTitleRule:
    message: str

    def check(self, item: LegacyVariantManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyVariantManifestValidator:
    """Runs every rule of a legacy variant manifest."""

    rules: list[LegacyVariantManifestRule]

    def validate(self, item: LegacyVariantManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyVariantManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyVariantManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_variant_manifest_validator() -> LegacyVariantManifestValidator:
    return LegacyVariantManifestValidator(
        rules=[LegacyVariantManifestBatchSizeRangeRule(min=16, max=64), LegacyVariantManifestRequiredOwnerTeamRule(message="legacy variant manifest needs an entry"), LegacyVariantManifestRequiredTitleRule(message="legacy variant manifest needs this field")],
    )


class LegacyVariantManifestStore(Protocol):
    """Keeps legacy variant manifests by code."""

    def find(self, code: str) -> LegacyVariantManifest | None: ...

    def save(self, item: LegacyVariantManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyVariantManifest]: ...


@dataclass
class MemoryLegacyVariantManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyVariantManifest]
    order: list[str]

    def find(self, code: str) -> LegacyVariantManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyVariantManifest) -> None:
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

    def list(self) -> list[LegacyVariantManifest]:
        out: list[LegacyVariantManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_variant_manifest_store() -> LegacyVariantManifestStore:
    return MemoryLegacyVariantManifestStore(items={}, order=[])


@dataclass
class CachedLegacyVariantManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyVariantManifestStore
    entries: dict[str, LegacyVariantManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyVariantManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyVariantManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyVariantManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyVariantManifest]:
        return self.inner.list()


def new_cached_legacy_variant_manifest_store(
    inner: MemoryLegacyVariantManifestStore,
    ttl: int,
    clock: Clock,
) -> LegacyVariantManifestStore:
    return CachedLegacyVariantManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyVariantManifestQuery:
    """Selects legacy variant manifests. Empty fields match all."""

    owner_team: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyVariantManifest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyVariantManifest]) -> list[LegacyVariantManifest]:
        matched: list[LegacyVariantManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_variant_manifests(
    store: LegacyVariantManifestStore,
    query: LegacyVariantManifestQuery,
) -> list[LegacyVariantManifest]:
    return query.apply(store.list())


@dataclass
class LegacyVariantManifestView:
    """How screens and exports show a legacy variant manifest."""

    code: str
    title_text: str
    version_text: str
    dataset_id: str
    owner_team_text: str
    batch_size: str
    revision_text: str
    rate: str
    unit: str
    model_id: str
    status_label: str


def to_legacy_variant_manifest_view(item: LegacyVariantManifest) -> LegacyVariantManifestView:
    return LegacyVariantManifestView(
        code=item.code,
        title_text=item.title,
        version_text=str(item.version),
        dataset_id=item.dataset_id,
        owner_team_text=item.owner_team,
        batch_size=str(item.batch_size),
        revision_text=str(item.revision),
        rate=format(item.rate, ".2f"),
        unit=item.unit,
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_variant_manifest_views(items: list[LegacyVariantManifest]) -> list[LegacyVariantManifestView]:
    views: list[LegacyVariantManifestView] = []
    for item in items:
        views.append(to_legacy_variant_manifest_view(item))
    return views


def sum_legacy_variant_manifest_view(view: LegacyVariantManifestView) -> float:
    parsed_version = int(view.version_text)
    parsed_batch_size = int(view.batch_size)
    parsed_revision = int(view.revision_text)
    return float(parsed_version) + float(parsed_batch_size) + float(parsed_revision)


@dataclass
class LegacyVariantManifestManager:
    """Moves legacy variant manifests through their life cycle and keeps a journal of what it did."""

    store: LegacyVariantManifestStore
    validator: LegacyVariantManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy variant manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyVariantManifestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy variant manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyVariantManifestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_legacy_variant_manifest_manager(
    store: LegacyVariantManifestStore,
    clock: Clock,
) -> LegacyVariantManifestManager:
    return LegacyVariantManifestManager(
        store=store,
        validator=default_legacy_variant_manifest_validator(),
        clock=clock,
        journal=[],
    )


def classify_legacy_variant_manifest(score: float) -> str:
    """Names the band a legacy variant manifest score falls in."""
    if score < 29.0:
        return "high"
    if score < 48.1:
        return "ok"
    if score < 97.7:
        return "minimal"
    return "medium"


def legacy_variant_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_variant_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23931.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23931.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_legacy_variant_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-variant-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
