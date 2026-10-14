"""Manual backfill manifests: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualBackfillManifestStatus(StrEnum):
    """Where a manual backfill manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualBackfillManifest:
    """One manual backfill manifest, with what the planners need to act on it."""

    code: str
    label: str
    minimum: float
    external_ref: str
    weight: float
    contact_email: str
    accuracy: float
    phone: str
    active: bool
    status: ManualBackfillManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBackfillManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualBackfillManifestStatus) -> bool:
        match self.status:
            case ManualBackfillManifestStatus.PROPOSED:
                match next_:
                    case ManualBackfillManifestStatus.APPROVED | ManualBackfillManifestStatus.REJECTED:
                        return True
                return False
            case ManualBackfillManifestStatus.APPROVED:
                return next_ == ManualBackfillManifestStatus.REJECTED or next_ == ManualBackfillManifestStatus.WITHDRAWN
            case ManualBackfillManifestStatus.REJECTED:
                match next_:
                    case ManualBackfillManifestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualBackfillManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual backfill manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual backfill manifest'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.accuracy - self.weight, 2)

    def copy(self) -> ManualBackfillManifest:
        return ManualBackfillManifest(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            external_ref=self.external_ref,
            weight=self.weight,
            contact_email=self.contact_email,
            accuracy=self.accuracy,
            phone=self.phone,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_backfill_manifest(code: str, label: str) -> ManualBackfillManifest:
    """Starts a manual backfill manifest in status proposed."""
    return ManualBackfillManifest(
        code=code,
        label=label,
        minimum=0.0,
        external_ref="",
        weight=0.0,
        contact_email="",
        accuracy=0.0,
        phone="",
        active=False,
        status=ManualBackfillManifestStatus.PROPOSED,
    )


class ManualBackfillManifestRule(Protocol):
    """A rule a manual backfill manifest must pass. Check returns its problems, or none."""

    def check(self, item: ManualBackfillManifest) -> list[str]: ...


@dataclass
class ManualBackfillManifestActiveGuardRule:
    limit: float

    def check(self, item: ManualBackfillManifest) -> list[str]:
        if item.active and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while active"]
        return []


@dataclass
class ManualBackfillManifestRequiredContactEmailRule:
    message: str

    def check(self, item: ManualBackfillManifest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBackfillManifestCodePrefixRule:
    prefix: str

    def check(self, item: ManualBackfillManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualBackfillManifestValidator:
    """Runs every rule of a manual backfill manifest."""

    rules: list[ManualBackfillManifestRule]

    def validate(self, item: ManualBackfillManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualBackfillManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualBackfillManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_backfill_manifest_validator() -> ManualBackfillManifestValidator:
    return ManualBackfillManifestValidator(
        rules=[ManualBackfillManifestActiveGuardRule(limit=5.9), ManualBackfillManifestRequiredContactEmailRule(message="manual backfill manifest needs this field"), ManualBackfillManifestCodePrefixRule(prefix="OPS")],
    )


class ManualBackfillManifestStore(Protocol):
    """Keeps manual backfill manifests by code."""

    def find(self, code: str) -> ManualBackfillManifest | None: ...

    def save(self, item: ManualBackfillManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBackfillManifest]: ...


@dataclass
class MemoryManualBackfillManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBackfillManifest]
    order: list[str]

    def find(self, code: str) -> ManualBackfillManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBackfillManifest) -> None:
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

    def list(self) -> list[ManualBackfillManifest]:
        out: list[ManualBackfillManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_backfill_manifest_store() -> ManualBackfillManifestStore:
    return MemoryManualBackfillManifestStore(items={}, order=[])


@dataclass
class CachedManualBackfillManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBackfillManifestStore
    entries: dict[str, ManualBackfillManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBackfillManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBackfillManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBackfillManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBackfillManifest]:
        return self.inner.list()


def new_cached_manual_backfill_manifest_store(
    inner: MemoryManualBackfillManifestStore,
    ttl: int,
    clock: Clock,
) -> ManualBackfillManifestStore:
    return CachedManualBackfillManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualBackfillManifestQuery:
    """Selects manual backfill manifests. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBackfillManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBackfillManifest]) -> list[ManualBackfillManifest]:
        matched: list[ManualBackfillManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_backfill_manifests(
    store: ManualBackfillManifestStore,
    query: ManualBackfillManifestQuery,
) -> list[ManualBackfillManifest]:
    return query.apply(store.list())


class ManualBackfillManifestFactor(Protocol):
    """One step of the manual backfill manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualBackfillManifest, value: float) -> float: ...


@dataclass
class MinimumManualBackfillManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualBackfillManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualBackfillManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualBackfillManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualBackfillManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualBackfillManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualBackfillManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualBackfillManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualBackfillManifestEngine:
    """Runs the manual backfill manifest steps in order and keeps a trace of each."""

    steps: list[ManualBackfillManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualBackfillManifest) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualBackfillManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_backfill_manifest_engine(flags: Registry) -> ManualBackfillManifestEngine:
    return ManualBackfillManifestEngine(
        steps=[MinimumManualBackfillManifestAdjuster(minimum=35.7), FlaggedManualBackfillManifestAdjuster(flags=flags, flag="manual-backfill-manifest-fallback", percent=9.7), TieredManualBackfillManifestAdjuster(bounds=[239.0, 4703.0, 7694.0, 8793.0], rates=[1.13, 1.0, 0.97, 1.09]), CapManualBackfillManifestAdjuster(cap=29560.0)],
        trace=[],
        floor=0.4,
        ceiling=66556.4,
    )


@dataclass
class ManualBackfillManifestView:
    """How screens and exports show a manual backfill manifest."""

    code: str
    label: str
    minimum: str
    external_ref_text: str
    weight: str
    contact_email: str
    accuracy: str
    phone: str
    active_text: str
    status_label: str


def to_manual_backfill_manifest_view(item: ManualBackfillManifest) -> ManualBackfillManifestView:
    return ManualBackfillManifestView(
        code=item.code,
        label=truncate(item.label, 80),
        minimum=format(item.minimum, ".2f"),
        external_ref_text=truncate(item.external_ref, 64),
        weight=format(item.weight, ".2f"),
        contact_email=item.contact_email,
        accuracy=format(item.accuracy, ".2f"),
        phone=truncate(item.phone, 40),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_backfill_manifest_views(items: list[ManualBackfillManifest]) -> list[ManualBackfillManifestView]:
    views: list[ManualBackfillManifestView] = []
    for item in items:
        views.append(to_manual_backfill_manifest_view(item))
    return views


def sum_manual_backfill_manifest_view(view: ManualBackfillManifestView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_weight = float(view.weight)
    parsed_accuracy = float(view.accuracy)
    return parsed_minimum + parsed_weight + parsed_accuracy


@dataclass
class ManualBackfillManifestManager:
    """Moves manual backfill manifests through their life cycle and keeps a journal of what it did."""

    store: ManualBackfillManifestStore
    validator: ManualBackfillManifestValidator
    clock: Clock
    journal: list[str]
    engine: ManualBackfillManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualBackfillManifestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualBackfillManifestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill manifest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_backfill_manifest_manager(
    store: ManualBackfillManifestStore,
    clock: Clock,
    flags: Registry,
) -> ManualBackfillManifestManager:
    return ManualBackfillManifestManager(
        store=store,
        validator=default_manual_backfill_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_backfill_manifest_engine(flags),
    )


def manual_backfill_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def manual_backfill_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
