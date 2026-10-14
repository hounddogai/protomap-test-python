"""Lenient audit preferences: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientAuditPreferenceStatus(StrEnum):
    """Where a lenient audit preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientAuditPreference:
    """A lenient audit preference as the audit team keeps it."""

    code: str
    label: str
    limit: int
    region: str
    bytes_scanned: int
    sequence: int
    owner_id: str
    minimum: float
    reviewer: str
    job_id: str
    status: LenientAuditPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAuditPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientAuditPreferenceStatus) -> bool:
        match self.status:
            case LenientAuditPreferenceStatus.CREATED:
                match next_:
                    case LenientAuditPreferenceStatus.VALIDATED | LenientAuditPreferenceStatus.RETIRED:
                        return True
                return False
            case LenientAuditPreferenceStatus.VALIDATED:
                match next_:
                    case LenientAuditPreferenceStatus.RETIRED:
                        return True
                return False
            case LenientAuditPreferenceStatus.PUBLISHED:
                match next_:
                    case LenientAuditPreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientAuditPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient audit preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(self.minimum + float(self.limit), 2)

    def copy(self) -> LenientAuditPreference:
        return LenientAuditPreference(
            code=self.code,
            label=self.label,
            limit=self.limit,
            region=self.region,
            bytes_scanned=self.bytes_scanned,
            sequence=self.sequence,
            owner_id=self.owner_id,
            minimum=self.minimum,
            reviewer=self.reviewer,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_audit_preference(code: str, label: str) -> LenientAuditPreference:
    """Starts a lenient audit preference in status created."""
    return LenientAuditPreference(
        code=code,
        label=label,
        limit=0,
        region="",
        bytes_scanned=0,
        sequence=0,
        owner_id="",
        minimum=0.0,
        reviewer="",
        job_id="",
        status=LenientAuditPreferenceStatus.CREATED,
    )


class LenientAuditPreferenceRule(Protocol):
    """A rule a lenient audit preference must pass. Check returns its problems, or none."""

    def check(self, item: LenientAuditPreference) -> list[str]: ...


@dataclass
class LenientAuditPreferenceRequiredOwnerIdRule:
    message: str

    def check(self, item: LenientAuditPreference) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAuditPreferenceRequiredCodeRule:
    message: str

    def check(self, item: LenientAuditPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAuditPreferenceSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LenientAuditPreference) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAuditPreferenceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LenientAuditPreference) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAuditPreferenceRequiredLabelRule:
    message: str

    def check(self, item: LenientAuditPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAuditPreferenceValidator:
    """Runs every rule of a lenient audit preference."""

    rules: list[LenientAuditPreferenceRule]

    def validate(self, item: LenientAuditPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientAuditPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAuditPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_audit_preference_validator() -> LenientAuditPreferenceValidator:
    return LenientAuditPreferenceValidator(
        rules=[LenientAuditPreferenceRequiredOwnerIdRule(message="lenient audit preference needs a value"), LenientAuditPreferenceRequiredCodeRule(message="lenient audit preference needs this field"), LenientAuditPreferenceSequenceRangeRule(min=120, max=120), LenientAuditPreferenceMinimumRangeRule(min=6.9, max=437.3), LenientAuditPreferenceRequiredLabelRule(message="lenient audit preference needs this field")],
    )


class LenientAuditPreferenceStore(Protocol):
    """Keeps lenient audit preferences by code."""

    def find(self, code: str) -> LenientAuditPreference | None: ...

    def save(self, item: LenientAuditPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientAuditPreference]: ...


@dataclass
class MemoryLenientAuditPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientAuditPreference]
    order: list[str]

    def find(self, code: str) -> LenientAuditPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientAuditPreference) -> None:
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

    def list(self) -> list[LenientAuditPreference]:
        out: list[LenientAuditPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_audit_preference_store() -> LenientAuditPreferenceStore:
    return MemoryLenientAuditPreferenceStore(items={}, order=[])


@dataclass
class CachedLenientAuditPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientAuditPreferenceStore
    entries: dict[str, LenientAuditPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientAuditPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientAuditPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientAuditPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientAuditPreference]:
        return self.inner.list()


def new_cached_lenient_audit_preference_store(
    inner: MemoryLenientAuditPreferenceStore,
    ttl: int,
    clock: Clock,
) -> LenientAuditPreferenceStore:
    return CachedLenientAuditPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientAuditPreferenceQuery:
    """Selects lenient audit preferences. Empty fields match all."""

    region: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientAuditPreference) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientAuditPreference]) -> list[LenientAuditPreference]:
        matched: list[LenientAuditPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_audit_preferences(
    store: LenientAuditPreferenceStore,
    query: LenientAuditPreferenceQuery,
) -> list[LenientAuditPreference]:
    return query.apply(store.list())


class LenientAuditPreferenceModifier(Protocol):
    """One step of the lenient audit preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAuditPreference, value: float) -> float: ...


@dataclass
class PercentLenientAuditPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAuditPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientAuditPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientAuditPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientAuditPreferenceBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: LenientAuditPreference, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumLenientAuditPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientAuditPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientAuditPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientAuditPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientAuditPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientAuditPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientAuditPreferenceEngine:
    """Runs the lenient audit preference steps in order and keeps a trace of each."""

    steps: list[LenientAuditPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientAuditPreference) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[LenientAuditPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_audit_preference_engine(flags: Registry) -> LenientAuditPreferenceEngine:
    return LenientAuditPreferenceEngine(
        steps=[PercentLenientAuditPreferenceAdjuster(percent=-0.5), CapLenientAuditPreferenceAdjuster(cap=5037.0), LenientAuditPreferenceBytesScannedOffsetAdjuster(weight=1.06), MinimumLenientAuditPreferenceAdjuster(minimum=3.8), TieredLenientAuditPreferenceAdjuster(bounds=[946.0, 4862.0, 8558.0], rates=[0.89, 1.18, 0.91]), FlaggedLenientAuditPreferenceAdjuster(flags=flags, flag="lenient-audit-preference-batched", percent=-9.7)],
        trace=[],
        floor=2.2,
        ceiling=26964.4,
    )


@dataclass
class LenientAuditPreferenceView:
    """How screens and exports show a lenient audit preference."""

    code: str
    label_text: str
    limit: str
    region_text: str
    bytes_scanned: str
    sequence: str
    owner_id: str
    minimum: str
    reviewer_text: str
    job_id: str
    status_label: str


def to_lenient_audit_preference_view(item: LenientAuditPreference) -> LenientAuditPreferenceView:
    return LenientAuditPreferenceView(
        code=truncate(item.code, 120),
        label_text=item.label,
        limit=str(item.limit),
        region_text=truncate(item.region, 80),
        bytes_scanned=str(item.bytes_scanned),
        sequence=str(item.sequence),
        owner_id=item.owner_id,
        minimum=format(item.minimum, ".2f"),
        reviewer_text=truncate(item.reviewer, 120),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_audit_preference_views(items: list[LenientAuditPreference]) -> list[LenientAuditPreferenceView]:
    views: list[LenientAuditPreferenceView] = []
    for item in items:
        views.append(to_lenient_audit_preference_view(item))
    return views


def sum_lenient_audit_preference_view(view: LenientAuditPreferenceView) -> float:
    parsed_limit = int(view.limit)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_sequence = int(view.sequence)
    return float(parsed_limit) + float(parsed_bytes_scanned) + float(parsed_sequence)


@dataclass
class LenientAuditPreferenceReport:
    """Totals of lenient audit preferences by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_lenient_audit_preference_report(
    title: str,
    items: list[LenientAuditPreference],
    clock: Clock,
) -> LenientAuditPreferenceReport:
    groups: dict[str, list[LenientAuditPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientAuditPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return LenientAuditPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientAuditPreferenceWorkflow:
    """Moves lenient audit preferences through their life cycle and keeps a journal of what it did."""

    store: LenientAuditPreferenceStore
    validator: LenientAuditPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: LenientAuditPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientAuditPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientAuditPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient audit preference {code} not found")
        result = self.engine.evaluate(item)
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


def new_lenient_audit_preference_workflow(
    store: LenientAuditPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> LenientAuditPreferenceWorkflow:
    return LenientAuditPreferenceWorkflow(
        store=store,
        validator=default_lenient_audit_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_audit_preference_engine(flags),
    )


def classify_lenient_audit_preference(score: float) -> str:
    """Names the band a lenient audit preference score falls in."""
    if score < 2.0:
        return "low"
    if score < 67.1:
        return "ok"
    return "medium"


def lenient_audit_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def lenient_audit_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46016.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46016.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_audit_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-audit-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
