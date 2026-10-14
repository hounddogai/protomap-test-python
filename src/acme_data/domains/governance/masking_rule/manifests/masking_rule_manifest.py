"""Masking rule manifests: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.score.lenient_consent_score import LenientConsentScore
from acme_data.domains.governance.consent.score.seasonal_consent_baseline import seasonal_consent_baseline_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MaskingRuleManifestStatus(StrEnum):
    """Where a masking rule manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MaskingRuleManifest:
    """A masking rule manifest as the masking rule team keeps it."""

    code: str
    name: str
    job_id: str
    notes: str
    region: str
    approved: bool
    drift: float
    window_days: int
    status: MaskingRuleManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleManifestStatus) -> bool:
        match self.status:
            case MaskingRuleManifestStatus.IDLE:
                match next_:
                    case MaskingRuleManifestStatus.READY:
                        return True
                return False
            case MaskingRuleManifestStatus.WARMING:
                return next_ == MaskingRuleManifestStatus.DRAINING
            case MaskingRuleManifestStatus.READY:
                return next_ == MaskingRuleManifestStatus.DRAINING
            case MaskingRuleManifestStatus.DRAINING:
                match next_:
                    case MaskingRuleManifestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(self.drift * float(self.window_days), 2)

    def copy(self) -> MaskingRuleManifest:
        return MaskingRuleManifest(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            notes=self.notes,
            region=self.region,
            approved=self.approved,
            drift=self.drift,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_masking_rule_manifest(code: str, name: str) -> MaskingRuleManifest:
    """Starts a masking rule manifest in status idle."""
    return MaskingRuleManifest(
        code=code,
        name=name,
        job_id="",
        notes="",
        region="",
        approved=False,
        drift=0.0,
        window_days=0,
        status=MaskingRuleManifestStatus.IDLE,
    )


class MaskingRuleManifestRule(Protocol):
    """A rule a masking rule manifest must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleManifest) -> list[str]: ...


@dataclass
class MaskingRuleManifestRequiredJobIdRule:
    message: str

    def check(self, item: MaskingRuleManifest) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleManifestRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleManifestNameLengthRule:
    max_length: int

    def check(self, item: MaskingRuleManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleManifestCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleManifestRequiredNotesRule:
    message: str

    def check(self, item: MaskingRuleManifest) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleManifestDriftRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleManifest) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleManifestValidator:
    """Runs every rule of a masking rule manifest."""

    rules: list[MaskingRuleManifestRule]

    def validate(self, item: MaskingRuleManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_manifest_validator() -> MaskingRuleManifestValidator:
    return MaskingRuleManifestValidator(
        rules=[MaskingRuleManifestRequiredJobIdRule(message="masking rule manifest needs an entry"), MaskingRuleManifestRequiredCodeRule(message="masking rule manifest needs this field"), MaskingRuleManifestNameLengthRule(max_length=255), MaskingRuleManifestCodePrefixRule(prefix="REF"), MaskingRuleManifestRequiredNotesRule(message="masking rule manifest needs a value"), MaskingRuleManifestDriftRangeRule(min=3.1, max=230.2)],
    )


class MaskingRuleManifestStore(Protocol):
    """Keeps masking rule manifests by code."""

    def find(self, code: str) -> MaskingRuleManifest | None: ...

    def save(self, item: MaskingRuleManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleManifest]: ...


@dataclass
class MemoryMaskingRuleManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleManifest]
    order: list[str]

    def find(self, code: str) -> MaskingRuleManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleManifest) -> None:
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

    def list(self) -> list[MaskingRuleManifest]:
        out: list[MaskingRuleManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_manifest_store() -> MaskingRuleManifestStore:
    return MemoryMaskingRuleManifestStore(items={}, order=[])


@dataclass
class CachedMaskingRuleManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleManifestStore
    entries: dict[str, MaskingRuleManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleManifest]:
        return self.inner.list()


def new_cached_masking_rule_manifest_store(
    inner: MemoryMaskingRuleManifestStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleManifestStore:
    return CachedMaskingRuleManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleManifestQuery:
    """Selects masking rule manifests. Empty fields match all."""

    region: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleManifest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleManifest]) -> list[MaskingRuleManifest]:
        matched: list[MaskingRuleManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_manifests(
    store: MaskingRuleManifestStore,
    query: MaskingRuleManifestQuery,
) -> list[MaskingRuleManifest]:
    return query.apply(store.list())


class MaskingRuleManifestAdjuster(Protocol):
    """One step of the masking rule manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleManifest, value: float) -> float: ...


@dataclass
class RoundingMaskingRuleManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedMaskingRuleManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionMaskingRuleManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: MaskingRuleManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MaskingRuleManifestEngine:
    """Runs the masking rule manifest steps in order and keeps a trace of each."""

    steps: list[MaskingRuleManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MaskingRuleManifest) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_masking_rule_manifest_engine(flags: Registry) -> MaskingRuleManifestEngine:
    return MaskingRuleManifestEngine(
        steps=[RoundingMaskingRuleManifestAdjuster(step=0.1), FlaggedMaskingRuleManifestAdjuster(flags=flags, flag="masking-rule-manifest-default", percent=-0.2), RegionMaskingRuleManifestAdjuster(factors={"north": 1.35})],
        trace=[],
        floor=1.8,
        ceiling=7310.3,
    )


@dataclass
class MaskingRuleManifestView:
    """How screens and exports show a masking rule manifest."""

    code: str
    name: str
    job_id_text: str
    notes_text: str
    region: str
    approved: str
    drift: str
    window_days_text: str
    status_label: str


def to_masking_rule_manifest_view(item: MaskingRuleManifest) -> MaskingRuleManifestView:
    return MaskingRuleManifestView(
        code=item.code,
        name=item.name,
        job_id_text=truncate(item.job_id, 64),
        notes_text=truncate(item.notes, 80),
        region=item.region,
        approved=f"{item.approved}",
        drift=format(item.drift, ".2f"),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_manifest_views(items: list[MaskingRuleManifest]) -> list[MaskingRuleManifestView]:
    views: list[MaskingRuleManifestView] = []
    for item in items:
        views.append(to_masking_rule_manifest_view(item))
    return views


def sum_masking_rule_manifest_view(view: MaskingRuleManifestView) -> float:
    parsed_drift = float(view.drift)
    parsed_window_days = int(view.window_days_text)
    return parsed_drift + float(parsed_window_days)


@dataclass
class MaskingRuleManifestReport:
    """Totals of masking rule manifests by region."""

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


def build_masking_rule_manifest_report(
    title: str,
    items: list[MaskingRuleManifest],
    clock: Clock,
) -> MaskingRuleManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRuleManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MaskingRuleManifestWorkflow:
    """Moves masking rule manifests through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleManifestStore
    validator: MaskingRuleManifestValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleManifestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleManifestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule manifest {code} not found")
        result = self.engine.run(item)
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


def new_masking_rule_manifest_workflow(
    store: MaskingRuleManifestStore,
    clock: Clock,
    flags: Registry,
) -> MaskingRuleManifestWorkflow:
    return MaskingRuleManifestWorkflow(
        store=store,
        validator=default_masking_rule_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_manifest_engine(flags),
    )


def probe_masking_rule_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def masking_rule_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def masking_rule_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71504.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71504.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_consent_scores_for_manifest(items: list[LenientConsentScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_masking_rule_manifests_from_score(items: list[LenientConsentScore]) -> list[MaskingRuleManifest]:
    out: list[MaskingRuleManifest] = []
    for item in items:
        derived = new_masking_rule_manifest(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_masking_rule_manifest(item: MaskingRuleManifest) -> float:
    return seasonal_consent_baseline_weight(7, True)
