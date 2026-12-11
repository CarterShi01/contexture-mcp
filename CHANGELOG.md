# Changelog

All notable user-facing changes are recorded here. Contexture follows
[Semantic Versioning](https://semver.org/). Beginning with 1.0, incompatible
public API changes require a new major version.

## [Unreleased]

### Changed

- **Breaking:** the directory form is now `contexture.directory/v2`, and a
  Skill folder in it is a standard Agent Skill
  ([agentskills.io](https://agentskills.io/specification)) and nothing else.
  `SKILL.md` front matter carries only what that specification defines: `name`
  (equal to the folder name), `description`, and whatever other keys the
  author wrote (`license`, `compatibility`, `metadata`, `allowed-tools`, ...).
  Files bundled with a Skill (`scripts/`, `references/`, `assets/`, anything
  else in the folder) are kept byte for byte, up to 64 files and 1 MiB per
  Skill; they used to be ignored. What only the graph knows about a Skill (node
  id, `uses`, `mutable`, extensions, translations, a name or description the
  specification cannot spell) moved from the front matter to a `skills` record
  in `.contexture/directory.json`, keyed by folder path. A Skill folder without
  a record is a new Skill, so any Agent Skill folder can be dropped in; a
  folder moved to another Role keeps its record. Front matter is read as the
  block subset of YAML that Agent Skills use (plain, quoted, `|` and `>`
  scalars, nested mappings, sequences) with no YAML dependency. A `v1`
  directory is refused. `ROLE.md` and Tool cards are unchanged.
- A Skill's other front matter and its bundled files are stored on the node as
  the inert extension `agentskills.io:skill`.

### Added

- Opening a Skill on the managed surface now lists the files bundled with it
  (`files`: `path`, `bytes`, `ref`), and `contexture_open` on a file's `ref`
  (`<skill ref>#<path>`) returns that one file: `text`, or `base64` when it is
  not UTF-8 text. Nothing but the Skill body is loaded until a file is asked
  for, the same rules decide who may open the Skill and its files, and a Skill
  without bundled files answers exactly as before.

### Added

- Subject usage beside telemetry (ADR 026): a Tool declares which business
  objects one call touched (`subjects = Subjects.template("project://{project}")`,
  `Subjects.result("ref")`); `LedgerTelemetry(ledger)` records one use after
  every invocation and lets an application's own HTTP handlers record into the
  same ledger. Repeats within ten minutes count once, failed calls are not uses,
  and only per-day totals are kept (`InMemoryUsageLedger`, `SqliteUsageLedger`).
  `query()` returns windows, last read and write, and a decaying score.
  Import from `contexture.usage`.

### Added

- A sentence for the person above each gateway result
  ([ADR 027](docs/adr/027-a-sentence-for-the-person-above-each-result.md)).
  `Presentation(outcome=OutcomePresentation(...))` puts one declared line, such
  as `Read Projects › List projects`, in front of the payload as its own text
  block; a refusal is named by its stable code's phrase. A narrated gateway is
  text only: it declares no `outputSchema` and returns no `structuredContent`,
  because several Hosts show and forward nothing else once a structured result
  is present. Both wires narrate. On the managed wire,
  `ManagedMCPServer(node_titles=...)` supplies labels by node ID where the graph
  has no title, and `attended=...` keeps the plain result (structured payload
  included) for requests no person is watching. Without an outcome nothing
  changes.
- Every Role, Skill and Tool takes an optional `label`: what a person calls
  it, declared beside its name and description. A label is never part of a
  routing card, a payload or a lowered graph. `Presentation(labels={ref: ...})`
  is one language's translation table, and `compiled.labels(locale)`
  (`contexture.server.node_labels`) derives `ref -> label`. An application that
  declares an outcome must name every node: compilation lists the refs that
  have no label.
- Listed Prompts and Resources on the managed wire carry the label of the node
  they open as their `title` when a presentation is configured.
- `ManagedRequest.lineage(reference)`: the names and catalog titles from the
  root down to a node the request may see, for display.

### Fixed

- `ManagedMCPServer(presentation=...)` publishes the human presentation of
  ADR 024 on the managed wire: the server's title and description, and the five
  gateway titles in both Tool `title` and `annotations.title`. Until now only
  the static server did, so an application that moved to the managed runtime
  silently went back to showing people `contexture_invoke_read_only`. Pass one
  resolved `Presentation` (`resolve_presentation(catalog, locale)[1]`); omitting
  it keeps the Tool list exactly as it was.
- Managed MCP now distinguishes caller JSON Schema failures, stable revision
  conflicts, authorization refusals, and internal handler failures without
  exposing handler diagnostics. Previously SDK-wrapped failures were all
  reported as `permission_denied`.

### Performance

- `ManagedRuntime` verifies a generation's execution adapters (registration
  match and full input-schema check for every binding) once per generation
  instead of on every request. Both the generation's plan and the adapter
  registrations are immutable, so the verdict is reused only for the same
  generation object; a new generation is verified in full and a failed
  preflight is never remembered. With about 120 Tools this removed roughly
  180 ms of synchronous event-loop work from every managed request and Tool
  call.

## [2.2.0] - 2026-11-10

### Added

- Directory form `contexture.directory/v1` (`contexture.core.graph.directory`):
  `encode_directory` writes selected nodes as plain Markdown/JSON files
  (Role folders with `ROLE.md`, Agent Skill compatible `SKILL.md`, Tool cards),
  `select_nodes(mutable_only=..., changed_since=...)` chooses business-neutral
  scopes, and `overlay_directory` turns an edited directory into a complete
  candidate. `ManagedGraphHost.export_directory` / `import_directory` commit
  it through the ordinary reconcile transaction, so protection and admission
  still decide.
- `GraphOwner.provenance` / `ManagedGraphHost.provenance()`: the journal's
  `actor_ref`, `written_at` and `reason` for every committed revision.

### Fixed

- Strict managed journals now support local Windows NTFS with native file and
  directory-handle flushes, byte-range owner locking, and fail-closed owner
  and DACL validation. Reparse points, inherited journal-root permissions and
  allow entries for other principals remain refused.

## [2.1.1] - 2026-11-08

### Fixed

- `ManagedMCPServer` binds the verified bearer principal (`current_principal()`)
  for every managed Tool and publication call, as the static gateway does.
  Previously Host policies that resolve identity from the current principal
  refused every authenticated managed request over HTTP.

## [2.1.0] - 2026-11-08

### Added

- `ManagedMCPServer(selection_resolver=...)`: an optional trusted Host port
  returning request-scoped subtree anchors (for example from a
  `Contexture-Select` header) that are passed to `ManagedRuntime.request(
  selection=...)`. It only attenuates: runtime authorization still bounds every
  request, and a non-frozenset result is refused as `permission_denied`.

## [2.0.1] - 2026-11-08

### Fixed

- `ReleaseManager.wait()` returns `status="failed"` as soon as this instance's
  latest attempt for the awaited release ended without serving it (refused,
  failed, timed out or cancelled) and nothing is running or queued for it,
  instead of reporting `pending` only when the timeout expires. The cause is in
  `result.local.last_error` / `last_attempt`.
- Durable churn workload reads command receipts before closing the owner.

## [2.0.0] - 2026-11-08

The managed (dynamic, versioned) runtime becomes the 2.0 line. The static
`Contexture(...).compile()` API is unchanged; breaking changes affect the
managed graph APIs that were introduced as candidates after 1.1.

### Breaking

- Replay is registry-free: `apply_event`, `apply_facts`, `History.bootstrap`
  and `History.append` no longer accept `publication_contracts`. Registry
  evidence is indexed by exact binding descriptor (collection, mapping values
  or resolver) and is checked only for new candidates.
- Mutability: a locked node protects only its own surface; mutable members of
  a locked parent are fully editable; new members of a locked parent must be
  mutable. Locked nodes whose agent context changes are reported as
  `protected_dependents` (preview receipt field, part of admission impact).
- Granular `PresentationPut`/`PresentationRemoved` facts were removed.
- `diff.behavior_diff` and the `diff` alias were removed; `execution_diff` and
  `surface_diff` take ExecutionManifests / StructuralPlans.
- `GraphOwner` keeps no receipt copy and a bounded `history_window`; older
  revisions are rebuilt from the journal. `History(records)` verifies every link.
- The managed specification is accepted as the v1 baseline.

### Added

- `settle()` (public), `ManagedRuntime.graph_id`, `TypeHintBinding.call_contract` and
  `ManagedMCPServer.build(auth=...)`
  for hosts composing managed runtimes from static Tools.

- Added the candidate managed runtime for trees that change while agents use
  them: `ManagedGraphHost` (`contexture.server.managed_host`) composes a durable
  single-owner FileJournal, admitted idempotent graph transactions, replayable
  history with per-node history, stable-ID/execution/surface diffs and revert,
  explicit releases, and atomic hot swap where each request pins one immutable
  generation. `python_tool` registers an async Python handler as a binding; the
  managed schema ships with the package. See the
  [managed runtime guide](docs/guides/managed-runtime.md) and
  `examples/managed_dynamic_tree.py`.
- Added framework-level export/import and three-way merge for managed graphs:
  self-digested graph bundles (whole graph or subtrees with external refs),
  identity `preserve` (default) or `remap`, imports and merges committed as
  ordinary admitted transactions, conflict reports with explicit resolutions,
  and verified history bundles importable into a fresh store.
- Added the versioned, immutable `contexture.node-catalog/v1` read model over
  compiled Role, Skill, and Tool graphs, with deterministic JSON/digests,
  namespaced application contributors, `contexture catalog`, and common APIs
  on runtime and disclosure-only compiled applications.
- Added the loopback-only `contexture debug` inspector with a read-only HTTP
  API, ETag/304 support, Host/Origin validation, browser security headers, and
  no Tool invocation route.
- Added `ExplicitSchemaTool` for generated proxy adapters whose JSON Schema is
  owned by an external contract. The declared Draft 2020-12 schema is both
  disclosed and applied before invocation.

### Compatibility

- Node Catalog is an application/developer read model and does not change the
  fixed MCP gateway, progressive disclosure payloads, or the pinned 0.16
  cross-language release inventory. TypeScript and Go do not claim this
  post-1.1 extension until they implement its neutral corpus themselves.

## [1.1.0] - 2026-11-04

### Added

- Added SDK-independent `Presentation` and `GatewayPresentation` declarations
  for a human server title/description and five application-specific gateway
  titles.
- Added `NodePresentation` and `PresentationCatalog` for localized routing
  cards. Locale resolution uses exact tag, parent tag, then explicit default;
  all configured node refs are validated during compilation.
- When explicitly configured, MCP publishes gateway titles in both standard
  Tool `title` and compatibility `annotations.title` fields while preserving
  every machine name, schema, description, and read-only classification.
- Applications that omit Presentation retain the exact 1.0 MCP Tool metadata.

### Documentation

- Accepted [ADR 024](docs/adr/024-machine-identity-and-human-presentation.md),
  including the static-per-surface and Host-rendering boundaries.
- Accepted [ADR 025](docs/adr/025-localized-node-presentation.md), defining
  per-server locale selection and the boundary between presentation copy and
  semantic instructions.

## [1.0.0] - 2026-09-11

### Stable release

- Establish the first coordinated stable Contexture release for Python,
  TypeScript, and Go from the verified 0.16 cross-language baseline.
- Freeze the documented declaration, inspection, CLI, MCP, REST, identity,
  selection, lifecycle, and telemetry surfaces as the 1.x compatibility
  contract.
- Publish Python as `contexture-mcp`; the sibling release workflows publish
  `@contexture/mcp` and `github.com/CarterShi01/contexture-mcp-go` at the same
  semantic version.
- Remove the retired validation-only case study and its parity-ledger
  exceptions from the release repository.

## [0.16.0] - 2026-09-10

### Added

- Added optional `Role.pre_process` and `Role.post_process` members, each a
  specialized Role with ordinary containment, selection, Channels, and Tool
  Binding behavior.
- Added the public `binding_instruction(source, body, *, action=None)` helper
  for application-owned hard rules that cannot be enforced in code.
- Framework process obligations now use fixed head and tail markers and a
  separate `>>> REQUIRED:` action line.

### Changed

- Replaced the framework-level `Publication` concept and `publication=` slot
  with `PostProcess` / `post_process=`. No compatibility alias is provided.
- PreProcess contracts are composed before unchanged business instructions and
  explicitly return the Agent to owner work; PostProcess contracts remain after
  business instructions and preserve truthful failure and approval reporting.
- Accepted [ADR 023](docs/adr/023-process-members-and-instruction-emphasis.md),
  superseding ADR 021.

### Compatibility

- Applications without process members retain exact ROUTE and ACTIVE output.
  Process members do not add callbacks, workflow state, or execution guarantees;
  only explicit Tool calls have effects.
- Python 0.16.0 is a breaking pre-1.0 release for applications using the old
  `Publication` name or `publication` payload field. No TypeScript or Go parity
  is claimed by this release.

## [0.15.0] - 2026-09-08

### Added

- Added the non-activating `INSPECT` disclosure level and read-only
  `contexture_inspect(refs)` gateway for comparing one to 32 candidate nodes.
- INSPECT returns only existing descriptions as pure routing cards for each
  target, its direct members, and declared uses. It adds no authored details
  field and discloses no instructions or execution facets.
- Added separate inspection telemetry so candidate evaluation is not counted
  as ACTIVE Role or Skill use.

### Changed

- The fixed runtime gateway now contains five Tools; disclosure-only surfaces
  contain discover, inspect, and open. Existing ROUTE and ACTIVE payloads are
  unchanged.
- Accepted [ADR 022](docs/adr/022-inspect-is-a-non-activating-structural-view.md).

## [0.14.0] - 2026-09-08

### Added

- `Publication`, a specialized Role with the inherited constructor and ordinary
  Role cards, and optional `Role.publication` for a constructed finishing
  procedure with dedicated capabilities or shared Tool `uses`.
- ACTIVE owners designate the Publication with a ref string and append a
  framework contract to open it before finishing and follow its procedure with
  results and evidence. Business `Role.instructions` remains unchanged;
  Publication details stay hidden until opened.

### Compatibility

- No Publication means exact existing ROUTE/ACTIVE output and no extra
  obligations. Publications use ordinary validated containment and
  complete-subtree selection, not alternative work branches or automatic
  containment-tree inheritance.
- The four gateways, Tool-only execution, approval boundaries, and existing
  Prompt/Resource exposure pointers are unchanged. No automatic execution or
  guarantee of external Agent compliance is introduced.

### Documentation

- Accepted [ADR 021](docs/adr/021-role-publication-and-instruction-composition.md)
  and documented authoring, instruction composition, and the normative optional
  Role member contract.
- Publication extension evidence is in `tests/test_publication.py` and
  `tests/test_publication_integration.py`,
  separately from the unchanged 16 legacy conformance rules and 0.12
  fixture/golden inventories. No TypeScript or Go parity claim is added.

## [0.13.0] - 2026-09-07

### Added

- Added segment-aware path selection through `SurfaceSelection`,
  `HeaderSurfaceSelector`, the `surface_selector=` server argument, and
  `Contexture-Select`. Exact deep refs select a complete subtree, while a
  terminal `/*` expands only direct members.
- Selected descendants are promoted to surface roots without disclosing their
  ancestors or siblings. Path-aware ceilings and intersections keep the
  narrower overlapping subtree.

### Changed

- Instructions, discovery, navigation, invocation, MCP publications,
  completion, errors, dependency cards, and invocation graph introspection now
  share the generalized path-selected surface.
- `RootSelection`, the Root-prefixed selector classes, and
  `Contexture-Roots` remain compatibility aliases for 0.11/0.12 applications.

### Documentation

- Link the guarded TypeScript and Go binding scaffolds from the English,
  Simplified Chinese, and language-neutral entry points.

## [0.12.0rc1] - 2026-09-06

### Added

- English and Simplified Chinese README and onboarding handbook.
- CI on Python 3.11–3.14, strict distribution checks, an installed-wheel type
  consumer, and public API snapshots.
- TestPyPI and PyPI Trusted Publishing workflows with OIDC attestations.
- Contributor, security, and reproducible release guidance.

### Changed

- Python 3.11 is now the minimum supported version; Python 3.10 is no longer
  supported.
- Runtime dependencies are bounded to compatible major versions of AnyIO,
  `mcp`, and `mcp-types`; the Python 3.10-only `tomli` dependency was removed.
- The documented public authoring and server APIs are narrower. Low-level
  compiler, surface, binding, and gateway objects remain implementation detail.
- Package metadata now uses SPDX/PEP 639 licensing and points to the current
  repository.

### Fixed

- The shipped type contract now models each Tool's custom `invoke()` signature
  correctly and matches runtime exports.
- `LICENSE` is included in both the wheel and source distribution.

## [0.11.0] - 2026-09-06

- Added request-selected complete root surfaces for HTTP deployments.

## [0.10.0] - 2026-09-05

- Added prompt-only roots, separating user-controlled command trees from model
  discovery.

## [0.9.0] - 2026-08-29

- Published the MCP 2.x compatibility contract and dependency boundary.

## [0.8.0] - 2026-08-29

- Added the shared REST Controller surface, runtime graph introspection,
  telemetry, and MCP 2.0 permission refusal handling.

## [0.6.0] - 2026-08-21

- Established the application-first authoring path and current
  register–compile–disclose architecture.

[Unreleased]: https://github.com/CarterShi01/contexture-mcp/compare/v2.2.0...HEAD
[2.2.0]: https://github.com/CarterShi01/contexture-mcp/compare/v2.1.1...v2.2.0
[2.1.1]: https://github.com/CarterShi01/contexture-mcp/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/CarterShi01/contexture-mcp/compare/v2.0.1...v2.1.0
[2.0.1]: https://github.com/CarterShi01/contexture-mcp/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/CarterShi01/contexture-mcp/compare/v1.1.0...v2.0.0
[1.1.0]: https://github.com/CarterShi01/contexture-mcp/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/CarterShi01/contexture-mcp/compare/v0.11.0...v1.0.0
[0.16.0]: https://github.com/CarterShi01/contexture-mcp/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/CarterShi01/contexture-mcp/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/CarterShi01/contexture-mcp/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/CarterShi01/contexture-mcp/compare/v0.12.0rc1...v0.13.0
[0.12.0rc1]: https://github.com/CarterShi01/contexture-mcp/compare/v0.11.0...v0.12.0rc1
[0.11.0]: https://github.com/CarterShi01/contexture-mcp/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/CarterShi01/contexture-mcp/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/CarterShi01/contexture-mcp/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/CarterShi01/contexture-mcp/compare/v0.6.0...v0.8.0
[0.6.0]: https://github.com/CarterShi01/contexture-mcp/releases/tag/v0.6.0
