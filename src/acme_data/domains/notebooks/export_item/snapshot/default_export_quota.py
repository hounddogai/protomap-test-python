"""Default export quotas: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultExportQuotaStatus(StrEnum):
    """Where a default export quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultExportQuota:
    """The record of a default export quota and its current status."""

    code: str
    label: str
    tags: list[str]
    external_ref: str
    retries: int
    approved: bool
    owner_id: str
    updated_at: int
    status: DefaultExportQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExportQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultExportQuotaStatus) -> bool:
        match self.status:
            case DefaultExportQuotaStatus.REQUESTED:
                return next_ == DefaultExportQuotaStatus.GRANTED
            case DefaultExportQuotaStatus.GRANTED:
                return next_ == DefaultExportQuotaStatus.EXPIRED
            case DefaultExportQuotaStatus.REVOKED:
                match next_:
                    case DefaultExportQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultExportQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default export quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.retries) * float(self.updated_at), 2)

    def copy(self) -> DefaultExportQuota:
        return DefaultExportQuota(
            code=self.code,
            label=self.label,
            tags=self.tags,
            external_ref=self.external_ref,
            retries=self.retries,
            approved=self.approved,
            owner_id=self.owner_id,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_export_quota(code: str, label: str) -> DefaultExportQuota:
    """Starts a default export quota in status requested."""
    return DefaultExportQuota(
        code=code,
        label=label,
        tags=[],
        external_ref="",
        retries=0,
        approved=False,
        owner_id="",
        updated_at=0,
        status=DefaultExportQuotaStatus.REQUESTED,
    )


class DefaultExportQuotaRule(Protocol):
    """A rule a default export quota must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExportQuota) -> list[str]: ...


@dataclass
class DefaultExportQuotaCodePrefixRule:
    prefix: str

    def check(self, item: DefaultExportQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultExportQuotaRequiredOwnerIdRule:
    message: str

    def check(self, item: DefaultExportQuota) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportQuotaRequiredExternalRefRule:
    message: str

    def check(self, item: DefaultExportQuota) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportQuotaAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DefaultExportQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class DefaultExportQuotaValidator:
    """Runs every rule of a default export quota."""

    rules: list[DefaultExportQuotaRule]

    def validate(self, item: DefaultExportQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultExportQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExportQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_export_quota_validator() -> DefaultExportQuotaValidator:
    return DefaultExportQuotaValidator(
        rules=[DefaultExportQuotaCodePrefixRule(prefix="Q"), DefaultExportQuotaRequiredOwnerIdRule(message="default export quota needs an entry"), DefaultExportQuotaRequiredExternalRefRule(message="default export quota needs a value"), DefaultExportQuotaAllowedLabelRule(allowed=["tiered"])],
    )


class DefaultExportQuotaStore(Protocol):
    """Keeps default export quotas by code."""

    def find(self, code: str) -> DefaultExportQuota | None: ...

    def save(self, item: DefaultExportQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExportQuota]: ...


@dataclass
class MemoryDefaultExportQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExportQuota]
    order: list[str]

    def find(self, code: str) -> DefaultExportQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExportQuota) -> None:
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

    def list(self) -> list[DefaultExportQuota]:
        out: list[DefaultExportQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_export_quota_store() -> DefaultExportQuotaStore:
    return MemoryDefaultExportQuotaStore(items={}, order=[])


@dataclass
class CachedDefaultExportQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExportQuotaStore
    entries: dict[str, DefaultExportQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExportQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExportQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExportQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExportQuota]:
        return self.inner.list()


def new_cached_default_export_quota_store(
    inner: MemoryDefaultExportQuotaStore,
    ttl: int,
    clock: Clock,
) -> DefaultExportQuotaStore:
    return CachedDefaultExportQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExportQuotaQuery:
    """Selects default export quotas. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExportQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExportQuota]) -> list[DefaultExportQuota]:
        matched: list[DefaultExportQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_export_quotas(
    store: DefaultExportQuotaStore,
    query: DefaultExportQuotaQuery,
) -> list[DefaultExportQuota]:
    return query.apply(store.list())


class DefaultExportQuotaAdjuster(Protocol):
    """One step of the default export quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExportQuota, value: float) -> float: ...


@dataclass
class CapDefaultExportQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultExportQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultExportQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultExportQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDefaultExportQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultExportQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultExportQuotaUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: DefaultExportQuota, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class DefaultExportQuotaEngine:
    """Runs the default export quota steps in order and keeps a trace of each."""

    steps: list[DefaultExportQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultExportQuota) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultExportQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_export_quota_engine() -> DefaultExportQuotaEngine:
    return DefaultExportQuotaEngine(
        steps=[CapDefaultExportQuotaAdjuster(cap=3857.0), MinimumDefaultExportQuotaAdjuster(minimum=15.9), RoundingDefaultExportQuotaAdjuster(step=1.0), DefaultExportQuotaUpdatedAtOffsetAdjuster(weight=0.29)],
        trace=[],
        floor=0.5,
        ceiling=3886.3,
    )


@dataclass
class DefaultExportQuotaView:
    """How screens and exports show a default export quota."""

    code: str
    label: str
    external_ref: str
    retries: str
    approved_text: str
    owner_id_text: str
    updated_at_text: str
    status_label: str


def to_default_export_quota_view(item: DefaultExportQuota) -> DefaultExportQuotaView:
    return DefaultExportQuotaView(
        code=item.code,
        label=item.label,
        external_ref=truncate(item.external_ref, 80),
        retries=str(item.retries),
        approved_text=f"{item.approved}",
        owner_id_text=item.owner_id,
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_export_quota_views(items: list[DefaultExportQuota]) -> list[DefaultExportQuotaView]:
    views: list[DefaultExportQuotaView] = []
    for item in items:
        views.append(to_default_export_quota_view(item))
    return views


def sum_default_export_quota_view(view: DefaultExportQuotaView) -> float:
    parsed_retries = int(view.retries)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_retries) + float(parsed_updated_at)


@dataclass
class DefaultExportQuotaReport:
    """Totals of default export quotas by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_default_export_quota_report(
    title: str,
    items: list[DefaultExportQuota],
    clock: Clock,
) -> DefaultExportQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultExportQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultExportQuotaDesk:
    """Moves default export quotas through their life cycle and keeps a journal of what it did."""

    store: DefaultExportQuotaStore
    validator: DefaultExportQuotaValidator
    clock: Clock
    journal: list[str]
    engine: DefaultExportQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultExportQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultExportQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export quota {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_export_quota_desk(store: DefaultExportQuotaStore, clock: Clock) -> DefaultExportQuotaDesk:
    return DefaultExportQuotaDesk(
        store=store,
        validator=default_default_export_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_default_export_quota_engine(),
    )


def probe_default_export_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-export-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_export_quota(score: float) -> str:
    """Names the band a default export quota score falls in."""
    if score < 39.8:
        return "watch"
    if score < 71.9:
        return "medium"
    return "elevated"


def default_export_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_default_export_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
