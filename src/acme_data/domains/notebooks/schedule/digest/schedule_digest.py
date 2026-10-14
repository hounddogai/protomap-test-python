"""Schedule digests: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.targets.capped_parameter_checkpoint import CappedParameterCheckpoint
from acme_data.domains.notebooks.parameter.targets.parameter_preference import parameter_preference_weight
from acme_data.domains.notebooks.schedule.policy.global_schedule_entry import GlobalScheduleEntry
from acme_data.domains.notebooks.schedule.policy.seasonal_schedule_policy import classify_seasonal_schedule_policy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduleDigestStatus(StrEnum):
    """Where a schedule digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduleDigest:
    """The record of a schedule digest and its current status."""

    code: str
    label: str
    summary: str
    attributes: dict[str, str]
    ratio: float
    null_ratio: float
    model_id: str
    status: ScheduleDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduleDigestStatus) -> bool:
        match self.status:
            case ScheduleDigestStatus.REQUESTED:
                match next_:
                    case ScheduleDigestStatus.REVOKED | ScheduleDigestStatus.EXPIRED:
                        return True
                return False
            case ScheduleDigestStatus.GRANTED:
                return next_ == ScheduleDigestStatus.EXPIRED
            case ScheduleDigestStatus.REVOKED:
                return next_ == ScheduleDigestStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduleDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schedule digest'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(self.null_ratio + self.ratio, 2)

    def copy(self) -> ScheduleDigest:
        return ScheduleDigest(
            code=self.code,
            label=self.label,
            summary=self.summary,
            attributes=self.attributes,
            ratio=self.ratio,
            null_ratio=self.null_ratio,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schedule_digest(code: str, label: str) -> ScheduleDigest:
    """Starts a schedule digest in status requested."""
    return ScheduleDigest(
        code=code,
        label=label,
        summary="",
        attributes={},
        ratio=0.0,
        null_ratio=0.0,
        model_id="",
        status=ScheduleDigestStatus.REQUESTED,
    )


class ScheduleDigestRule(Protocol):
    """A rule a schedule digest must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleDigest) -> list[str]: ...


@dataclass
class ScheduleDigestRequiredLabelRule:
    message: str

    def check(self, item: ScheduleDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleDigestRequiredCodeRule:
    message: str

    def check(self, item: ScheduleDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleDigestRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleDigest) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleDigestValidator:
    """Runs every rule of a schedule digest."""

    rules: list[ScheduleDigestRule]

    def validate(self, item: ScheduleDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_digest_validator() -> ScheduleDigestValidator:
    return ScheduleDigestValidator(
        rules=[ScheduleDigestRequiredLabelRule(message="schedule digest needs a value"), ScheduleDigestRequiredCodeRule(message="schedule digest needs this field"), ScheduleDigestRatioRangeRule(min=1.7, max=3872.3)],
    )


class ScheduleDigestStore(Protocol):
    """Keeps schedule digests by code."""

    def find(self, code: str) -> ScheduleDigest | None: ...

    def save(self, item: ScheduleDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleDigest]: ...


@dataclass
class MemoryScheduleDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleDigest]
    order: list[str]

    def find(self, code: str) -> ScheduleDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleDigest) -> None:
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

    def list(self) -> list[ScheduleDigest]:
        out: list[ScheduleDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_digest_store() -> ScheduleDigestStore:
    return MemoryScheduleDigestStore(items={}, order=[])


@dataclass
class CachedScheduleDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleDigestStore
    entries: dict[str, ScheduleDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleDigest]:
        return self.inner.list()


def new_cached_schedule_digest_store(
    inner: MemoryScheduleDigestStore,
    ttl: int,
    clock: Clock,
) -> ScheduleDigestStore:
    return CachedScheduleDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleDigestQuery:
    """Selects schedule digests. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleDigest]) -> list[ScheduleDigest]:
        matched: list[ScheduleDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_digests(store: ScheduleDigestStore, query: ScheduleDigestQuery) -> list[ScheduleDigest]:
    return query.apply(store.list())


class ScheduleDigestModifier(Protocol):
    """One step of the schedule digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleDigest, value: float) -> float: ...


@dataclass
class LabelScheduleDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduleDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumScheduleDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingScheduleDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduleDigestEngine:
    """Runs the schedule digest steps in order and keeps a trace of each."""

    steps: list[ScheduleDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduleDigest) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ScheduleDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schedule_digest_engine() -> ScheduleDigestEngine:
    return ScheduleDigestEngine(
        steps=[LabelScheduleDigestAdjuster(factors={"east": 1.29, "retail": 1.1, "west": 0.71}), MinimumScheduleDigestAdjuster(minimum=11.3), RoundingScheduleDigestAdjuster(step=1.0)],
        trace=[],
        floor=4.8,
        ceiling=59788.8,
    )


@dataclass
class ScheduleDigestView:
    """How screens and exports show a schedule digest."""

    code_text: str
    label_text: str
    summary_text: str
    ratio_text: str
    null_ratio: str
    model_id: str
    status_label: str


def to_schedule_digest_view(item: ScheduleDigest) -> ScheduleDigestView:
    return ScheduleDigestView(
        code_text=item.code,
        label_text=item.label,
        summary_text=item.summary,
        ratio_text=format(item.ratio, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_schedule_digest_views(items: list[ScheduleDigest]) -> list[ScheduleDigestView]:
    views: list[ScheduleDigestView] = []
    for item in items:
        views.append(to_schedule_digest_view(item))
    return views


def sum_schedule_digest_view(view: ScheduleDigestView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_ratio + parsed_null_ratio


@dataclass
class ScheduleDigestReport:
    """Totals of schedule digests by label."""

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


def build_schedule_digest_report(title: str, items: list[ScheduleDigest], clock: Clock) -> ScheduleDigestReport:
    groups: dict[str, list[ScheduleDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduleDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return ScheduleDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduleDigestCoordinator:
    """Moves schedule digests through their life cycle and keeps a journal of what it did."""

    store: ScheduleDigestStore
    validator: ScheduleDigestValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleDigestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleDigestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule digest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_schedule_digest_coordinator(store: ScheduleDigestStore, clock: Clock) -> ScheduleDigestCoordinator:
    return ScheduleDigestCoordinator(
        store=store,
        validator=default_schedule_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_digest_engine(),
    )


def probe_schedule_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def schedule_digest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_global_schedule_entries_for_digest(items: list[GlobalScheduleEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_schedule_digests_from_entry(items: list[GlobalScheduleEntry]) -> list[ScheduleDigest]:
    out: list[ScheduleDigest] = []
    for item in items:
        derived = new_schedule_digest(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_schedule_digest(item: ScheduleDigest) -> str:
    return classify_seasonal_schedule_policy(item.effective_value())


def summarize_capped_parameter_checkpoints_for_digest(items: list[CappedParameterCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_schedule_digests_from_checkpoint(items: list[CappedParameterCheckpoint]) -> list[ScheduleDigest]:
    out: list[ScheduleDigest] = []
    for item in items:
        derived = new_schedule_digest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_schedule_digest(item: ScheduleDigest) -> float:
    return parameter_preference_weight(5, True)
