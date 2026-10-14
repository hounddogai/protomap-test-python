"""Masking rule digests: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.claim.audit_override import AuditOverride
from acme_data.domains.governance.audit.claim.audit_rule import normalize_audit_rule_code
from acme_data.domains.governance.masking_rule.review.masking_rule_allocation import MaskingRuleAllocation
from acme_data.domains.governance.masking_rule.review.masking_rule_variance import masking_rule_variance_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MaskingRuleDigestStatus(StrEnum):
    """Where a masking rule digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MaskingRuleDigest:
    """The record of a masking rule digest and its current status."""

    code: str
    name: str
    channel: str
    contact_email: str
    category: str
    schema_version: int
    partition: str
    status: MaskingRuleDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleDigestStatus) -> bool:
        match self.status:
            case MaskingRuleDigestStatus.NEW:
                match next_:
                    case MaskingRuleDigestStatus.QUEUED:
                        return True
                return False
            case MaskingRuleDigestStatus.QUEUED:
                match next_:
                    case MaskingRuleDigestStatus.DONE:
                        return True
                return False
            case MaskingRuleDigestStatus.RUNNING:
                return next_ == MaskingRuleDigestStatus.DONE or next_ == MaskingRuleDigestStatus.FAILED
            case MaskingRuleDigestStatus.DONE:
                match next_:
                    case MaskingRuleDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> MaskingRuleDigest:
        return MaskingRuleDigest(
            code=self.code,
            name=self.name,
            channel=self.channel,
            contact_email=self.contact_email,
            category=self.category,
            schema_version=self.schema_version,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_masking_rule_digest(code: str, name: str) -> MaskingRuleDigest:
    """Starts a masking rule digest in status new."""
    return MaskingRuleDigest(
        code=code,
        name=name,
        channel="",
        contact_email="",
        category="",
        schema_version=0,
        partition="",
        status=MaskingRuleDigestStatus.NEW,
    )


class MaskingRuleDigestRule(Protocol):
    """A rule a masking rule digest must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleDigest) -> list[str]: ...


@dataclass
class MaskingRuleDigestRequiredContactEmailRule:
    message: str

    def check(self, item: MaskingRuleDigest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleDigestAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: MaskingRuleDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is out of range"]
        return []


@dataclass
class MaskingRuleDigestRequiredNameRule:
    message: str

    def check(self, item: MaskingRuleDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleDigestCodeLengthRule:
    max_length: int

    def check(self, item: MaskingRuleDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleDigestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleDigest) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleDigestValidator:
    """Runs every rule of a masking rule digest."""

    rules: list[MaskingRuleDigestRule]

    def validate(self, item: MaskingRuleDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_digest_validator() -> MaskingRuleDigestValidator:
    return MaskingRuleDigestValidator(
        rules=[MaskingRuleDigestRequiredContactEmailRule(message="masking rule digest needs an entry"), MaskingRuleDigestAllowedContactEmailRule(allowed=["legacy"]), MaskingRuleDigestRequiredNameRule(message="masking rule digest needs a value"), MaskingRuleDigestCodeLengthRule(max_length=64), MaskingRuleDigestSchemaVersionRangeRule(min=32, max=120)],
    )


class MaskingRuleDigestStore(Protocol):
    """Keeps masking rule digests by code."""

    def find(self, code: str) -> MaskingRuleDigest | None: ...

    def save(self, item: MaskingRuleDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleDigest]: ...


@dataclass
class MemoryMaskingRuleDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleDigest]
    order: list[str]

    def find(self, code: str) -> MaskingRuleDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleDigest) -> None:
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

    def list(self) -> list[MaskingRuleDigest]:
        out: list[MaskingRuleDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_digest_store() -> MaskingRuleDigestStore:
    return MemoryMaskingRuleDigestStore(items={}, order=[])


@dataclass
class CachedMaskingRuleDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleDigestStore
    entries: dict[str, MaskingRuleDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleDigest]:
        return self.inner.list()


def new_cached_masking_rule_digest_store(
    inner: MemoryMaskingRuleDigestStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleDigestStore:
    return CachedMaskingRuleDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleDigestQuery:
    """Selects masking rule digests. Empty fields match all."""

    channel: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleDigest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleDigest]) -> list[MaskingRuleDigest]:
        matched: list[MaskingRuleDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_digests(
    store: MaskingRuleDigestStore,
    query: MaskingRuleDigestQuery,
) -> list[MaskingRuleDigest]:
    return query.apply(store.list())


class MaskingRuleDigestModifier(Protocol):
    """One step of the masking rule digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleDigest, value: float) -> float: ...


@dataclass
class MinimumMaskingRuleDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingMaskingRuleDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredMaskingRuleDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelMaskingRuleDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: MaskingRuleDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MaskingRuleDigestSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: MaskingRuleDigest, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MaskingRuleDigestEngine:
    """Runs the masking rule digest steps in order and keeps a trace of each."""

    steps: list[MaskingRuleDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MaskingRuleDigest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_masking_rule_digest_engine() -> MaskingRuleDigestEngine:
    return MaskingRuleDigestEngine(
        steps=[MinimumMaskingRuleDigestAdjuster(minimum=1.0), RoundingMaskingRuleDigestAdjuster(step=0.1), TieredMaskingRuleDigestAdjuster(bounds=[477.0, 3189.0, 4964.0], rates=[0.83, 1.19, 0.91]), ChannelMaskingRuleDigestAdjuster(factors={"retail": 0.91}), MaskingRuleDigestSchemaVersionOffsetAdjuster(weight=1.48)],
        trace=[],
        floor=3.2,
        ceiling=38642.8,
    )


@dataclass
class MaskingRuleDigestView:
    """How screens and exports show a masking rule digest."""

    code_text: str
    name: str
    channel_text: str
    contact_email_text: str
    category: str
    schema_version: str
    partition_text: str
    status_label: str


def to_masking_rule_digest_view(item: MaskingRuleDigest) -> MaskingRuleDigestView:
    return MaskingRuleDigestView(
        code_text=item.code,
        name=item.name,
        channel_text=item.channel,
        contact_email_text=item.contact_email,
        category=item.category,
        schema_version=str(item.schema_version),
        partition_text=truncate(item.partition, 40),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_digest_views(items: list[MaskingRuleDigest]) -> list[MaskingRuleDigestView]:
    views: list[MaskingRuleDigestView] = []
    for item in items:
        views.append(to_masking_rule_digest_view(item))
    return views


def sum_masking_rule_digest_view(view: MaskingRuleDigestView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class MaskingRuleDigestReport:
    """Totals of masking rule digests by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_masking_rule_digest_report(
    title: str,
    items: list[MaskingRuleDigest],
    clock: Clock,
) -> MaskingRuleDigestReport:
    groups: dict[str, list[MaskingRuleDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MaskingRuleDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return MaskingRuleDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MaskingRuleDigestWorkflow:
    """Moves masking rule digests through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleDigestStore
    validator: MaskingRuleDigestValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleDigestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleDigestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule digest {code} not found")
        result = self.engine.compute(item)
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


def new_masking_rule_digest_workflow(store: MaskingRuleDigestStore, clock: Clock) -> MaskingRuleDigestWorkflow:
    return MaskingRuleDigestWorkflow(
        store=store,
        validator=default_masking_rule_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_digest_engine(),
    )


def classify_masking_rule_digest(score: float) -> str:
    """Names the band a masking rule digest score falls in."""
    if score < 12.1:
        return "watch"
    if score < 45.3:
        return "medium"
    if score < 48.2:
        return "minimal"
    if score < 49.9:
        return "high"
    return "critical"


def masking_rule_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_masking_rule_digest_code(code: str) -> str:
    """Puts a masking rule digest code in its canonical MRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRD-"):
        return clean
    return f"MRD-{clean.replace(' ', '-')}"


def summarize_audit_overrides_for_digest(items: list[AuditOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_masking_rule_digests_from_override(items: list[AuditOverride]) -> list[MaskingRuleDigest]:
    out: list[MaskingRuleDigest] = []
    for item in items:
        derived = new_masking_rule_digest(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def rank_masking_rule_digest(item: MaskingRuleDigest) -> str:
    return normalize_audit_rule_code(item.code)


def summarize_masking_rule_allocations_for_digest(items: list[MaskingRuleAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_masking_rule_digests_from_allocation(items: list[MaskingRuleAllocation]) -> list[MaskingRuleDigest]:
    out: list[MaskingRuleDigest] = []
    for item in items:
        derived = new_masking_rule_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_masking_rule_digest(item: MaskingRuleDigest) -> float:
    return masking_rule_variance_weight(1, True)
