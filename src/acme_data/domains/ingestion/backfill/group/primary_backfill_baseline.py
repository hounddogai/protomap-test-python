"""Primary backfill baselines: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.targets.legacy_throttle_metric import classify_legacy_throttle_metric
from acme_data.domains.ingestion.throttle.targets.manual_throttle_target import ManualThrottleTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryBackfillBaselineStatus(StrEnum):
    """Where a primary backfill baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryBackfillBaseline:
    """The record of a primary backfill baseline and its current status."""

    code: str
    name: str
    attributes: dict[str, str]
    batch_size: int
    label: str
    model_id: str
    created_at: int
    priority: int
    retries: int
    checksum: str
    cost: float
    status: PrimaryBackfillBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBackfillBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryBackfillBaselineStatus) -> bool:
        match self.status:
            case PrimaryBackfillBaselineStatus.PROPOSED:
                return next_ == PrimaryBackfillBaselineStatus.REJECTED or next_ == PrimaryBackfillBaselineStatus.WITHDRAWN
            case PrimaryBackfillBaselineStatus.APPROVED:
                match next_:
                    case PrimaryBackfillBaselineStatus.REJECTED | PrimaryBackfillBaselineStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryBackfillBaselineStatus.REJECTED:
                match next_:
                    case PrimaryBackfillBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryBackfillBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary backfill baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary backfill baseline'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.priority) * self.cost, 2)

    def copy(self) -> PrimaryBackfillBaseline:
        return PrimaryBackfillBaseline(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            batch_size=self.batch_size,
            label=self.label,
            model_id=self.model_id,
            created_at=self.created_at,
            priority=self.priority,
            retries=self.retries,
            checksum=self.checksum,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_backfill_baseline(code: str, name: str) -> PrimaryBackfillBaseline:
    """Starts a primary backfill baseline in status proposed."""
    return PrimaryBackfillBaseline(
        code=code,
        name=name,
        attributes={},
        batch_size=0,
        label="",
        model_id="",
        created_at=0,
        priority=0,
        retries=0,
        checksum="",
        cost=0.0,
        status=PrimaryBackfillBaselineStatus.PROPOSED,
    )


class PrimaryBackfillBaselineRule(Protocol):
    """A rule a primary backfill baseline must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryBackfillBaseline) -> list[str]: ...


@dataclass
class PrimaryBackfillBaselineRequiredNameRule:
    message: str

    def check(self, item: PrimaryBackfillBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryBackfillBaselineAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: PrimaryBackfillBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is out of range"]
        return []


@dataclass
class PrimaryBackfillBaselineCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryBackfillBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryBackfillBaselinePriorityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryBackfillBaseline) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class PrimaryBackfillBaselineValidator:
    """Runs every rule of a primary backfill baseline."""

    rules: list[PrimaryBackfillBaselineRule]

    def validate(self, item: PrimaryBackfillBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryBackfillBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryBackfillBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_backfill_baseline_validator() -> PrimaryBackfillBaselineValidator:
    return PrimaryBackfillBaselineValidator(
        rules=[PrimaryBackfillBaselineRequiredNameRule(message="primary backfill baseline needs a value"), PrimaryBackfillBaselineAllowedModelIdRule(allowed=[]), PrimaryBackfillBaselineCodePrefixRule(prefix="REF"), PrimaryBackfillBaselinePriorityRangeRule(min=32, max=120)],
    )


class PrimaryBackfillBaselineStore(Protocol):
    """Keeps primary backfill baselines by code."""

    def find(self, code: str) -> PrimaryBackfillBaseline | None: ...

    def save(self, item: PrimaryBackfillBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryBackfillBaseline]: ...


@dataclass
class MemoryPrimaryBackfillBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryBackfillBaseline]
    order: list[str]

    def find(self, code: str) -> PrimaryBackfillBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryBackfillBaseline) -> None:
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

    def list(self) -> list[PrimaryBackfillBaseline]:
        out: list[PrimaryBackfillBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_backfill_baseline_store() -> PrimaryBackfillBaselineStore:
    return MemoryPrimaryBackfillBaselineStore(items={}, order=[])


@dataclass
class CachedPrimaryBackfillBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryBackfillBaselineStore
    entries: dict[str, PrimaryBackfillBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryBackfillBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryBackfillBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryBackfillBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryBackfillBaseline]:
        return self.inner.list()


def new_cached_primary_backfill_baseline_store(
    inner: MemoryPrimaryBackfillBaselineStore,
    ttl: int,
    clock: Clock,
) -> PrimaryBackfillBaselineStore:
    return CachedPrimaryBackfillBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryBackfillBaselineQuery:
    """Selects primary backfill baselines. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryBackfillBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryBackfillBaseline]) -> list[PrimaryBackfillBaseline]:
        matched: list[PrimaryBackfillBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_backfill_baselines(
    store: PrimaryBackfillBaselineStore,
    query: PrimaryBackfillBaselineQuery,
) -> list[PrimaryBackfillBaseline]:
    return query.apply(store.list())


@dataclass
class PrimaryBackfillBaselineView:
    """How screens and exports show a primary backfill baseline."""

    code: str
    name: str
    batch_size_text: str
    label_text: str
    model_id: str
    created_at_text: str
    priority_text: str
    retries_text: str
    checksum_text: str
    cost: str
    status_label: str


def to_primary_backfill_baseline_view(item: PrimaryBackfillBaseline) -> PrimaryBackfillBaselineView:
    return PrimaryBackfillBaselineView(
        code=item.code,
        name=truncate(item.name, 40),
        batch_size_text=str(item.batch_size),
        label_text=truncate(item.label, 40),
        model_id=truncate(item.model_id, 80),
        created_at_text=str(item.created_at),
        priority_text=str(item.priority),
        retries_text=str(item.retries),
        checksum_text=item.checksum,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_backfill_baseline_views(items: list[PrimaryBackfillBaseline]) -> list[PrimaryBackfillBaselineView]:
    views: list[PrimaryBackfillBaselineView] = []
    for item in items:
        views.append(to_primary_backfill_baseline_view(item))
    return views


def sum_primary_backfill_baseline_view(view: PrimaryBackfillBaselineView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_created_at = int(view.created_at_text)
    parsed_priority = int(view.priority_text)
    return float(parsed_batch_size) + float(parsed_created_at) + float(parsed_priority)


@dataclass
class PrimaryBackfillBaselineReport:
    """Totals of primary backfill baselines by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_primary_backfill_baseline_report(
    title: str,
    items: list[PrimaryBackfillBaseline],
    clock: Clock,
) -> PrimaryBackfillBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryBackfillBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryBackfillBaselineManager:
    """Moves primary backfill baselines through their life cycle and keeps a journal of what it did."""

    store: PrimaryBackfillBaselineStore
    validator: PrimaryBackfillBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary backfill baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryBackfillBaselineStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary backfill baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryBackfillBaselineStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_backfill_baseline_manager(
    store: PrimaryBackfillBaselineStore,
    clock: Clock,
) -> PrimaryBackfillBaselineManager:
    return PrimaryBackfillBaselineManager(
        store=store,
        validator=default_primary_backfill_baseline_validator(),
        clock=clock,
        journal=[],
    )


def classify_primary_backfill_baseline(score: float) -> str:
    """Names the band a primary backfill baseline score falls in."""
    if score < 2.4:
        return "critical"
    if score < 4.7:
        return "elevated"
    if score < 49.4:
        return "medium"
    return "minimal"


def normalize_primary_backfill_baseline_code(code: str) -> str:
    """Puts a primary backfill baseline code in its canonical PBB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PBB-"):
        return clean
    return f"PBB-{clean.replace(' ', '-')}"


def summarize_manual_throttle_targets_for_baseline(items: list[ManualThrottleTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_primary_backfill_baselines_from_target(
    items: list[ManualThrottleTarget],
) -> list[PrimaryBackfillBaseline]:
    out: list[PrimaryBackfillBaseline] = []
    for item in items:
        derived = new_primary_backfill_baseline(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_primary_backfill_baseline(item: PrimaryBackfillBaseline) -> str:
    return classify_legacy_throttle_metric(item.weighted_exposure())
