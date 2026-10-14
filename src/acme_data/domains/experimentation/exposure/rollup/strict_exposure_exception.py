"""Strict exposure exceptions: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.agreement.manual_variant_cycle import manual_variant_cycle_weight
from acme_data.domains.experimentation.variant.agreement.variant_window import VariantWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictExposureExceptionStatus(StrEnum):
    """Where a strict exposure exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictExposureException:
    """A strict exposure exception. Its code is unique within a tenant."""

    code: str
    name: str
    external_ref: str
    retries: int
    feature_name: str
    sequence: int
    status: StrictExposureExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExposureExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictExposureExceptionStatus) -> bool:
        match self.status:
            case StrictExposureExceptionStatus.OPEN:
                match next_:
                    case StrictExposureExceptionStatus.ARCHIVED:
                        return True
                return False
            case StrictExposureExceptionStatus.IN_REVIEW:
                match next_:
                    case StrictExposureExceptionStatus.RESOLVED:
                        return True
                return False
            case StrictExposureExceptionStatus.RESOLVED:
                match next_:
                    case StrictExposureExceptionStatus.REOPENED | StrictExposureExceptionStatus.ARCHIVED:
                        return True
                return False
            case StrictExposureExceptionStatus.REOPENED:
                match next_:
                    case StrictExposureExceptionStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictExposureExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict exposure exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict exposure exception'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.retries) * float(self.sequence), 2)

    def copy(self) -> StrictExposureException:
        return StrictExposureException(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            retries=self.retries,
            feature_name=self.feature_name,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_exposure_exception(code: str, name: str) -> StrictExposureException:
    """Starts a strict exposure exception in status open."""
    return StrictExposureException(
        code=code,
        name=name,
        external_ref="",
        retries=0,
        feature_name="",
        sequence=0,
        status=StrictExposureExceptionStatus.OPEN,
    )


class StrictExposureExceptionRule(Protocol):
    """A rule a strict exposure exception must pass. Check returns its problems, or none."""

    def check(self, item: StrictExposureException) -> list[str]: ...


@dataclass
class StrictExposureExceptionRequiredCodeRule:
    message: str

    def check(self, item: StrictExposureException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExposureExceptionAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: StrictExposureException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is expired"]
        return []


@dataclass
class StrictExposureExceptionRequiredFeatureNameRule:
    message: str

    def check(self, item: StrictExposureException) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExposureExceptionCodePrefixRule:
    prefix: str

    def check(self, item: StrictExposureException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictExposureExceptionValidator:
    """Runs every rule of a strict exposure exception."""

    rules: list[StrictExposureExceptionRule]

    def validate(self, item: StrictExposureException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictExposureException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExposureException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_exposure_exception_validator() -> StrictExposureExceptionValidator:
    return StrictExposureExceptionValidator(
        rules=[StrictExposureExceptionRequiredCodeRule(message="strict exposure exception needs this field"), StrictExposureExceptionAllowedExternalRefRule(allowed=["pending"]), StrictExposureExceptionRequiredFeatureNameRule(message="strict exposure exception needs an entry"), StrictExposureExceptionCodePrefixRule(prefix="OPS")],
    )


class StrictExposureExceptionStore(Protocol):
    """Keeps strict exposure exceptions by code."""

    def find(self, code: str) -> StrictExposureException | None: ...

    def save(self, item: StrictExposureException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExposureException]: ...


@dataclass
class MemoryStrictExposureExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExposureException]
    order: list[str]

    def find(self, code: str) -> StrictExposureException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExposureException) -> None:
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

    def list(self) -> list[StrictExposureException]:
        out: list[StrictExposureException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_exposure_exception_store() -> StrictExposureExceptionStore:
    return MemoryStrictExposureExceptionStore(items={}, order=[])


@dataclass
class CachedStrictExposureExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExposureExceptionStore
    entries: dict[str, StrictExposureException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExposureException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExposureException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExposureException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExposureException]:
        return self.inner.list()


def new_cached_strict_exposure_exception_store(
    inner: MemoryStrictExposureExceptionStore,
    ttl: int,
    clock: Clock,
) -> StrictExposureExceptionStore:
    return CachedStrictExposureExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictExposureExceptionQuery:
    """Selects strict exposure exceptions. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExposureException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExposureException]) -> list[StrictExposureException]:
        matched: list[StrictExposureException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_exposure_exceptions(
    store: StrictExposureExceptionStore,
    query: StrictExposureExceptionQuery,
) -> list[StrictExposureException]:
    return query.apply(store.list())


class StrictExposureExceptionFactor(Protocol):
    """One step of the strict exposure exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictExposureException, value: float) -> float: ...


@dataclass
class RoundingStrictExposureExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictExposureException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStrictExposureExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictExposureException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictExposureExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictExposureException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameStrictExposureExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictExposureException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictExposureExceptionEngine:
    """Runs the strict exposure exception steps in order and keeps a trace of each."""

    steps: list[StrictExposureExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictExposureException) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictExposureException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_exposure_exception_engine() -> StrictExposureExceptionEngine:
    return StrictExposureExceptionEngine(
        steps=[RoundingStrictExposureExceptionAdjuster(step=0.5), PercentStrictExposureExceptionAdjuster(percent=-4.9), MinimumStrictExposureExceptionAdjuster(minimum=22.1), NameStrictExposureExceptionAdjuster(factors={"retail": 0.81, "online": 1.33, "central": 1.22})],
        trace=[],
        floor=0.0,
        ceiling=55442.2,
    )


@dataclass
class StrictExposureExceptionView:
    """How screens and exports show a strict exposure exception."""

    code: str
    name: str
    external_ref: str
    retries: str
    feature_name: str
    sequence_text: str
    status_label: str


def to_strict_exposure_exception_view(item: StrictExposureException) -> StrictExposureExceptionView:
    return StrictExposureExceptionView(
        code=item.code,
        name=truncate(item.name, 64),
        external_ref=item.external_ref,
        retries=str(item.retries),
        feature_name=item.feature_name,
        sequence_text=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_strict_exposure_exception_views(items: list[StrictExposureException]) -> list[StrictExposureExceptionView]:
    views: list[StrictExposureExceptionView] = []
    for item in items:
        views.append(to_strict_exposure_exception_view(item))
    return views


def sum_strict_exposure_exception_view(view: StrictExposureExceptionView) -> float:
    parsed_retries = int(view.retries)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_retries) + float(parsed_sequence)


@dataclass
class StrictExposureExceptionReport:
    """Totals of strict exposure exceptions by name."""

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


def build_strict_exposure_exception_report(
    title: str,
    items: list[StrictExposureException],
    clock: Clock,
) -> StrictExposureExceptionReport:
    groups: dict[str, list[StrictExposureException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictExposureException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return StrictExposureExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictExposureExceptionManager:
    """Moves strict exposure exceptions through their life cycle and keeps a journal of what it did."""

    store: StrictExposureExceptionStore
    validator: StrictExposureExceptionValidator
    clock: Clock
    journal: list[str]
    engine: StrictExposureExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict exposure exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictExposureExceptionStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict exposure exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictExposureExceptionStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict exposure exception {code} not found")
        result = self.engine.run(item)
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


def new_strict_exposure_exception_manager(
    store: StrictExposureExceptionStore,
    clock: Clock,
) -> StrictExposureExceptionManager:
    return StrictExposureExceptionManager(
        store=store,
        validator=default_strict_exposure_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_exposure_exception_engine(),
    )


def strict_exposure_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_strict_exposure_exception_code(code: str) -> str:
    """Puts a strict exposure exception code in its canonical SEE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEE-"):
        return clean
    return f"SEE-{clean.replace(' ', '-')}"


def classify_strict_exposure_exception(score: float) -> str:
    """Names the band a strict exposure exception score falls in."""
    if score < 46.6:
        return "elevated"
    if score < 62.3:
        return "ok"
    return "low"


def strict_exposure_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81724.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81724.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_variant_windows_for_exception(items: list[VariantWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_strict_exposure_exceptions_from_window(items: list[VariantWindow]) -> list[StrictExposureException]:
    out: list[StrictExposureException] = []
    for item in items:
        derived = new_strict_exposure_exception(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_strict_exposure_exception(item: StrictExposureException) -> float:
    return manual_variant_cycle_weight(9, True)
