# protomap-test-python

A synthetic Python code base for testing [ProtoMap](https://protomap.ai) by [HoundDog.ai](https://hounddog.ai). It is
part of the code of Acme, a fictional company.

The code mixes in, on purpose, what makes static analysis of real code bases hard, and `expected.json` is the answer key
of what a scanner should find in it.

Acme's code is spread over multiple repositories, one per programming language. They were generated together from one
catalog of Acme's APIs. Each owns its own domains and calls the others' services, so it holds copies of the protobuf
files it needs from them, byte for byte as their owners have them. Scan them together to follow calls and data from one
repository to another.

| Repository                                                                         | Language   |
|------------------------------------------------------------------------------------|------------|
| [protomap-test-csharp](https://github.com/hounddogai/protomap-test-csharp)         | C#         |
| [protomap-test-golang](https://github.com/hounddogai/protomap-test-golang)         | Go         |
| [protomap-test-java](https://github.com/hounddogai/protomap-test-java)             | Java       |
| [protomap-test-javascript](https://github.com/hounddogai/protomap-test-javascript) | JavaScript |
| [protomap-test-kotlin](https://github.com/hounddogai/protomap-test-kotlin)         | Kotlin     |
| **protomap-test-python** (this one)                                                | Python     |
| [protomap-test-rust](https://github.com/hounddogai/protomap-test-rust)             | Rust       |
| [protomap-test-swift](https://github.com/hounddogai/protomap-test-swift)           | Swift      |
| [protomap-test-typescript](https://github.com/hounddogai/protomap-test-typescript) | TypeScript |

## Repository Layout

A Python 3.12+ package under `src/acme_data` that separates each domain's transport handlers, workflows, typed mappers,
ports, and SQLAlchemy repositories. Domain packages vary between class handlers, mixins, dataclass services, and
module-level operations. A provider container supplies clients and database sessions.

The `acme-data` entry point registers every service on a `grpc.aio` server behind identity authentication, starts the
event bus consumer, and drains work on shutdown. Separate reconciliation, streaming index, and admin programs call the
same APIs.

## Build and Run

Create a virtual environment, install the package with its development dependencies, then check types and run the tests:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m mypy
.venv/bin/python -m unittest discover -s tests
```

The build backend runs `python -m grpc_tools.protoc` on the protobuf files in `proto/` and packages the `_pb2`,
`_pb2_grpc`, and `.pyi` files from `build/generated/`, which Git ignores. Run `.venv/bin/python tools/build_proto.py`
after editing a protobuf file. The tests exercise every handler with populated protobuf messages, a real loopback gRPC
server, and database writes.

`ACME_MESH`, `ACME_LISTEN`, `ACME_DATABASE_URL`, and `ACME_SERVICE_TOKEN`, the credential of the server's own calls,
configure a deployment. Locally, the database is `db.sqlite3`, which Git ignores.

## Added Code and Benchmark Labels

`tools/grow` (seed 20261116) added ordinary application code to this repository, and 16 programs whose jobs carry rpc
responses to other rpcs through constructs a static analysis cannot resolve. All of it is under `src/acme_data/kit/`,
`src/acme_data/domains/quality/`, `src/acme_data/domains/catalogops/`, `src/acme_data/domains/costops/`,
`src/acme_data/domains/streaming/`, `src/acme_data/domains/experimentation/`, `src/acme_data/domains/mlops/`,
`src/acme_data/domains/governance/`, `src/acme_data/domains/ingestion/`, `src/acme_data/domains/semantic/`,
`src/acme_data/domains/notebooks/`, `src/acme_data/ops/`.

- The ordinary code (domain models, validation rules, stores and caches, adjustment engines, reports, workflows, feature
  flags, retries, command-line tools, and unit tests) makes no gRPC calls, so it adds no flows.
- Each planted job reads one rpc's response and hands some of its fields to one or more implementations, each calling
  another rpc. Which implementations run is decidable from the code of the functions on the flow's path. A flow through
  one that runs is in `flows`, with a `pattern` ending in `_real`, or the plain pattern name when every implementation
  runs; one through an implementation that cannot run is in `forbidden_flows`, with the full source and target and a
  pattern ending in `_decoy`.
- `benchmark` in `expected.json` names the generator, its seed, the new patterns, the new code's path and function
  prefixes, and the planted programs' islands. The labels are complete for the new code: every real flow it creates is
  in `flows`, so a flow the scanner reports in the new code that is not there is false.
- New `flows` entries are `known_gap` unless the scanner already finds them. Unlike the other `forbidden_flows`, which
  only name a source, the `_decoy` entries name an endpoint pair; `fixture_coverage.rs`, which reads only their source
  and target kind, lists the ones the scanner reports.

| Pattern | What decides which implementation runs | True | False |
|---|---|---:|---:|
| `direct_call` | nothing: one concrete call, which the scanner finds certain | 68 | 0 |
| `dispatch_closure_map` | a map of closures, one called by a constant key | 77 | 148 |
| `dispatch_filter_loop` | a loop over keyed implementations that skips all but one key | 67 | 139 |
| `dispatch_func_value` | a function value a switch on a constant kind reassigns | 61 | 142 |
| `dispatch_index` | a list of implementations, one taken by a constant index | 73 | 123 |
| `dispatch_registry` | a registry of implementations looked up by a constant key | 124 | 235 |
| `dispatch_runtime` | run-time data, so each implementation may run | 134 | 0 |
| `dispatch_switch` | a selector's switch on a kind its caller passes as a constant | 92 | 191 |
| `fanout_all` | nothing: a loop runs every implementation | 67 | 0 |
