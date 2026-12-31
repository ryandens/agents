# Dagger performance plan

Started November 9, 2026. Preserve fresh Socket policy enforcement, full-source
security analysis, generated-code checks and both production architectures.

## Current priorities (reviewed December 29, 2026)

Optimize measured CI wall time while preserving every check, fresh policy gates,
report exports and both production architectures. Keep direct Dagger CLI entry
points and Dagger-native composition. Do not add a host runner or Just wrapper.

### Repository state verified in this review

- Clean checkout on `main`, reviewed at `67955b7`; the detached-checkout and active
  worktree instructions below are historical, not current working instructions.
- `.dagger-version` pins v1.0.0-beta.26 and `dagger.toml` selects Python SDK
  v1.9.0. #631 narrowed the frontend build context. #768 added
  `frontend-typecheck` (TypeScript 7.1 alongside 6), bringing discovery to 21.
- CI already runs `dagger api call ci export` once for checks and both reports.
  It enforces `reports/exit-code` separately and uploads available SARIF after
  failures. Preserve this contract. Main also exports an AMD64 image in a second
  invocation for Trivy; account for that time separately from PR validation.
- `backend/Dockerfile` already mounts `agents-nextjs-build` at `.next/cache` with
  `sharing=locked`. The local benchmark below is evidence of a small source-edit
  gain; this review did not run CI or establish cross-job reuse.
- The aggregate defaults to `parallel=2`, enforced by an asyncio semaphore.
  Changing `dagger check -j` will not tune this CI entry point.
- CI supplies `DAGGER_CLOUD_TOKEN`, but the workflow alone does not establish
  which engine/cache service is active or whether cache volumes survive jobs.

### December 29 Actions baseline and next run

Successful ubuntu-latest jobs, in seconds from Actions step timestamps. PR
revisions are head SHAs. Export includes Nix development shell startup.

| Run | Revision | Job | Install Nix | Checks + reports | Image export | Trivy |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [PR](https://github.com/ryandens/agents/actions/runs/52564909366) | b705913 | 347 | 9 | [311](https://dagger.cloud/ryandens/traces/89b26546013a5a03bbaf46227c0edb9d) | — | — |
| [PR](https://github.com/ryandens/agents/actions/runs/52563254037) | 6793783 | 358 | 11 | [318](https://dagger.cloud/ryandens/traces/e9d957837254e970dc90cd04270ad91a) | — | — |
| [PR](https://github.com/ryandens/agents/actions/runs/52561260631) | 459160b | 290 | 8 | [258](https://dagger.cloud/ryandens/traces/bf0b82df864aaf1a01c6d09143359e42) | — | — |
| [main](https://github.com/ryandens/agents/actions/runs/52564426151) | a57a458 | 384 | 9 | [302](https://dagger.cloud/ryandens/traces/52d9837aec9dc36bb869eed534f13ba8) | [26](https://dagger.cloud/ryandens/traces/7a46bc796d4fec921cb58307019f69de) | 11 |

PR medians were 347 s overall and 311 s for export. These revisions span
different workloads and predate the #768 merge. Use them for context only.

Once available on the default branch, dispatch **Dagger cache benchmark**
once on the revision under test. It runs four full exports at parallel=2 in
two serial jobs. Compare the first pass of each job for cross-job reuse and
each second pass against its own first pass for local reuse. Keep reports
outside the checkout so they cannot change the second pass's source digest.
The probe runs after each timed export and may warm CLI initialization.

Check the job summaries, compare both jobs' check URIs and record engine IDs
and cache settings from the logs or traces. The second pass should see its
own first marker. A marker from the other job demonstrates persistence of
the probe volume only. Missing markers may also indicate eviction or engine
routing. Locally the second invocation saw `a-1`. Hosted persistence remains
unverified. Compare trace hits for dependency installation, frontend compilation
and ARM64 steps separately before moving to the scheduler experiment.

### Ordered experiments and acceptance criteria

| Priority | Change or experiment | Evidence required to proceed |
| --- | --- | --- |
| 1 | Establish a current baseline and verify cross-job engine/cache persistence | Two separate jobs on the same revision; trace engine identity, cache configuration and representative reused operations. Distinguish layer/function hits from mutable cache-volume reuse. |
| 2 | Benchmark aggregate `parallel=2` versus `4` on the same runner class | At least three comparable runs per setting; lower median wall time without memory pressure, failures or a worse slowest run. Record CPU/memory and ARM emulation time. |
| 3 | Narrow deterministic inputs and isolate fresh policy evaluation | Unrelated edits reuse deterministic work; a newly blocked policy still rejects an otherwise warm workload at every public entry point. |
| 4 | Finish validation of the existing Next.js cache mount | Separate-job source-edit results, complete exported content, both architectures, smoke and policy contracts. Keep the modest local result in perspective. |
| 5 | Revisit duplicate main-only image orchestration and native check portability | Trace proves avoidable repeated work; preserve Trivy, fresh gates, report status and effective workspace configuration. |

The [November 16 CI baseline and cache experiment](dagger-performance-baseline.md)
and its November 17 follow-ups record the same-runner speedup and the cache
probes that missed on a later GitHub runner. Keep `parallel=2` based on the
small whole-job improvement and consistently longer ARM64 checks at four.
Use the current runner configuration as the baseline for future cache backend
evaluations and source-filtering experiments.

**1. Measure before choosing cache infrastructure.** Record the full job, Nix/setup,
Dagger initialization/discovery, checks/report export, image export and Trivy times.
Inspect the critical path rather than summing overlapping check durations. Capture
three current successful PR baselines and main separately; the November 9 baseline
predates later changes. Record revision, runner resources, engine/CLI/SDK versions,
cache state, trace/run links and check identities with every result.

Compare an unchanged repeat in the same job with an unchanged run in a separate
job. If reuse disappears across jobs, investigate the configured cache backend
before changing build code. Evaluate supported Cloud Engines or a persistent
self-hosted engine only against the pinned CLI's supported configuration. Compare
setup, network transfer and compute costs as well as build time; do not enable a
paid service or move credentials as part of a benchmark without agreed scope.
Do not restore a live engine directory using a generic Actions cache or clear the
shared engine to manufacture a cold run. Use an isolated benchmark engine/cache.

**2. Tune the scheduler actually used by CI.** Pass the `parallel` argument to
`ci` using syntax confirmed by the pinned CLI's help. The semaphore caps active
checks, not all dependency operations inside them. More concurrency can duplicate
resource contention, especially for Next.js, scanner processes and emulated ARM64
builds. Retain `BUILDPLATFORM` frontend compilation and both image checks. Consider
native ARM capacity only if traces show emulation on the critical path; splitting
jobs can lose shared work and introduce new cold engines.

**3. Design around Dagger's cache keys.** `AgentsCi` currently holds a broad source
Directory and a random `policy_run`. Filtering inside a function can preserve lower
container-layer hits while its receiver still invalidates the module-function
result. Move deterministic operations toward narrowly filtered inputs at function
boundaries or filtered Workspace reads at the leaves. Keep manifests and dependency
installation before application source; this is already implemented in several
paths and should not be rewritten without a demonstrated miss.

Use `cache="never"` or session freshness only where semantics require it. Removing
`policy_run` alone is unsafe: a cached outer application function could bypass an
inner fresh Socket gate. Design the uncached/session policy boundary first, then
prove blocked-policy behavior through image, export/publish, frontend, backend,
CLI and smoke entry points. Keep OpenGrep's mutable-rule freshness and single-scan
session reuse. Measure orchestration savings independently of compilation savings.

Audit read-only lint/test source copies for mounts where outputs need not persist
in the container. Do not mechanically replace copies: `.venv`, generated output,
static exports and production images must retain their intended contents. Keep
compiler/download caches optional accelerators; an empty cache must produce the
same correct output. Namespace incompatible toolchains/platforms where needed,
and measure lock contention before broadening locked cache mounts.

### Frontend context benchmark (November 17, 2026)

[Run 44245943386](https://github.com/ryandens/agents/actions/runs/44245943386)
compared the original frontend export with the narrower context from
[PR #631](https://github.com/ryandens/agents/pull/631). Each variant ran three
jobs on separate four-vCPU Ubuntu runners with the pinned Dagger CLI and the
same checkout. The control restored the original Dagger module from the PR
base. Each job ran the full aggregate first, then exported the frontend
from the same engine three times.

| Measurement | Original median (range) | Narrower context median (range) |
| --- | --- | --- |
| Aggregate on a fresh engine | 290.19s (288.68–291.68s) | 272.84s (229.02–278.15s) |
| First warm frontend export | 37.66s (37.22–37.70s) | 33.42s (28.06–34.15s) |
| Export after a backend-only edit | 17.06s (17.03–17.90s) | 14.26s (12.08–14.62s) |
| Export after adding a frontend asset | 22.52s (22.43–23.21s) | 19.76s (19.40–21.96s) |

All six jobs passed all 20 checks and both report exports. The candidate
module contract verified that the context digest stayed stable after a backend
edit and changed after a frontend edit. Both variants produced byte-identical
output after the backend edit and included the added frontend asset. The
candidate saved 17.35s at the median for the aggregate and 2.80s after the
backend edit. The logs give elapsed times but do not isolate Docker operation
cache hits from runner variation or policy and export overhead.
[Representative control trace](https://dagger.cloud/ryandens/traces/b1caa6127c114a2344ede20d066de6dc),
[representative candidate trace](https://dagger.cloud/ryandens/traces/858dbfb594873b54c173c8260ffd64eb).

**4. Use an edit matrix, not only unchanged builds.** Compare no change, frontend
source, backend source, lockfile and Dagger configuration changes. For frontend
edits, measure `pnpm run build` separately from policy and upload overhead; for
backend-only edits, check whether the frontend stage is actually reused. Verify
changed content appears in outputs and stale markers disappear. Do not infer a
cross-job compiler-cache hit merely from a cached build layer.

**5. Preserve native semantics while reducing orchestration.** The current CI
aggregate is a deliberate adaptation of Dagger's normal `dagger check` entry point.
Its raw TOML parsing and synthetic Workspace have the portability limits described
below. Prefer effective configuration/native APIs, validated on beta.26, before
supporting selected environments or additional CLI filtering. Do not resurrect the
rejected Python/GraphQL host runner. Consider same-session main image export only
if traces show savings beyond unavoidable tar export and fresh policy evaluation.
Keep export/upload failures and saved check status authoritative.

### Definition of an improvement

For each small implementation PR, record before/after median, range and absolute
seconds across at least three comparable runs, plus trace evidence explaining the
change. Keep PR and main results separate. Check discovery must match the baseline
identities (currently 21), with full-source security analysis, generated staleness,
policy contracts and both images intact. Compare selected checks first, then run
the full suite for behavioral changes. Documentation-only reviews need no builds.
No CI speedup is claimed by this plan revision.

### Official guidance used in this review

- [Python SDK](https://docs.dagger.io/reference/sdks/python/): filtered Workspace
  reads and async composition; apply these to reduce unnecessary inputs.
- [Directory API](https://docs.dagger.io/reference/api/directory/): pre/post-call
  filtering and mounts; evaluate read-only mounts where output semantics allow.
- [Module cache control](https://dagger.io/blog/cache-control-for-modules/):
  distinguish module-function caching from underlying operation caching and
  explicitly model side effects/freshness.
- [Checking your code](https://docs.dagger.io/using/checking/) and
  [Workspace API](https://docs.dagger.io/reference/api/workspace/): retain native
  discovery and configuration semantics as the aggregate evolves.
- [Dagger's cross-CI cache discussion](https://dagger.io/learn/share-go-build-cache-ci/):
  persistent/shared engine caching is distinct from per-run reuse. This Go example
  informs the experiment, not a recommendation to copy its module or commands.

Current online guidance may exceed beta.25's API. Confirm signatures and engine
options against the pinned generated clients/CLI before implementing any change.

## Previous handoff (November 11; historical)

The November 16 review above supersedes checkout, version and next-step details
in this handoff. Keep the experiment evidence below.

### Direct Dagger entry points required

**User decision:** invoke `dagger check` and other Dagger commands directly.
Do not delegate Dagger to Just and do not introduce a separate Python/GraphQL
runner for discovery, concurrency, authentication, check execution or reports.
Just remains appropriate for existing persistent host operations such as deploy,
local database administration and Safari permissions.

### Current code and PR state

- [PR #569](https://github.com/ryandens/agents/pull/569) is merged. Main commit
  `10979eda97de2200ac8ddeda502ce2b6217bdc1f` shares the Dockerfile frontend stage.
- [PR #570](https://github.com/ryandens/agents/pull/570) is merged. CI runs native
  checks and exports both security reports in one Dagger invocation. All 20 checks,
  failure exports, both SARIF uploads and one OpenGrep execution were verified.
  The original baseline check set is preserved. The rejected host runner remains
  removed. Configuration portability of the synthetic workspace remains a known
  limitation; see the official-guidance review below.
- [PR #575](https://github.com/ryandens/agents/pull/575) is merged. It suppresses
  Datadog's false positive for the initializer generated by Dagger's object_type.
- Active iteration: benchmark persistent frontend compilation caching on the
  authoritative Dockerfile path. Branch `codex/dagger-frontend-build-cache`,
  worktree `/private/tmp/agents-dagger-frontend-cache`.
- Prototype commit `d95fbc0077cd6885ebf327c6446ccb3282fe6647` remains in Git history
  for experimental evidence. Do not restore its architecture as the solution.
- The shared checkout `/Users/ryandens/git/ryandens/agents` is detached at
  `381459e`, with uncommitted leftovers from the already-merged #569 and a local
  copy of this plan. Preserve those files; continue from current main in a worktree.
- Commits use the repository's conventional-gitmoji skill. Git enables SSH signing
  through 1Password; signing previously waited for its approval prompt. Do not
  disable signing to bypass it. `op` shell login is a separate issue.

### Outstanding work

1. Keep the native CLI architecture. Investigate a small Dagger-native or upstream
   fix for nested local module loading; more workspace ignore patterns alone do
   not fix the identified engine path. Verify a newer engine actually fixes it
   before changing pins. Do not hand-edit generated clients or clear user caches.
2. Native CI validation is complete (PR #570). Preserve its single-session report
   contract. Configuration portability is a separate documented follow-up, not
   evidence of a faster build.
3. Preserve the full baseline check set: application tests, both image architectures,
   smoke, module contracts, Socket gates, Ruff and SDK generated-code staleness.
   Verify native discovery with `dagger check --list --format link`. Baseline links
   use the `dag+check://` prefix; artifact API links used `dag://` in the prototype.
4. Benchmark frontend filesystem caching next (iteration 4). Next.js 16.4.5's
   bundled documentation and runtime defaults enable production Turbopack disk
   caching already; no experimental opt-in is needed. Its `.next/cache` directory
   must survive source-edit rebuilds in the Dockerfile frontend stage. Compare
   cold, unchanged and edited-source builds and verify updated exported content.
   Keep random Socket key isolation (iteration 3) separate: removing receiver
   state alone could let a cached application function bypass a fresh policy gate.
   Establish orchestration savings before taking on that restructuring.
5. Finish unchanged/source-edit frontend reuse measurements and cross-job engine
   cache verification. A Cloud token alone is not evidence of persistent caching.
6. Open incremental PRs as work becomes reviewable, run appropriate checks, and
   leave merging and deployment to the user. No release or Terraform changes are
   needed for this performance work.

### Evidence and validation limits

- Pinned CLI/engine: `v1.0.0-beta.25`; engine source commit `a45241b2`. The host
  PATH CLI was beta.11, so use `nix develop --no-write-lock-file --command dagger`.
  Python SDK/runtime pins are v1.7.0; reviewing v1.8.0 showed generator import fixes,
  not an established fix for the engine's nested host import. Recheck upstream.
- `core/schema/module_tree.go:hostTreeModuleSource` imports the entire local
  context with only `.git` excluded. Trace evidence showed 3m32s traversing an
  ignored 12 GB `.claude` directory before reaching `.venv`. The same problem was
  reproduced on a fresh engine; the shared engine/cache was never reset.
- A Directory-backed, explicitly filtered Workspace avoided that import. The
  prototype discovered the original 20 checks in 7.6s with a roughly 10 MB upload,
  and real module contracts completed from the original checkout in 57.7s.
  This validates the engine-path diagnosis, not the rejected runner architecture.
- Prototype native/API discovery matched 21 checks only because it added its own
  runner test. The accepted baseline remains 20 after removing that prototype.
- Prototype scanner/workflow/runner checks and both SARIF exports passed in 43.7s.
  Trace [3091a3fab088caa88ac14e633c7f2760](https://dagger.cloud/ryandens/traces/3091a3fab088caa88ac14e633c7f2760)
  had exactly one real OpenGrep process for check plus export. Both policy codes
  were zero. A real failed scan also failed the run while both reports exported.
- Its 11 unit tests and Ruff passed, but those tests belonged to the rejected
  runner and were removed with it. They are not validation of a future native fix.
- Prototype [CI run 42941655616](https://github.com/ryandens/agents/actions/runs/42941655616)
  was still running at the last observation; Promptfoo passed. Check the run for
  any useful diagnostics. A later documentation/revert push may supersede it.
- `/tmp` logs and diagnostic scripts were cleared between sessions. Durable
  evidence is in this plan, Git history, linked CI runs, engine source and Cloud
  traces. Do not assume the old local log paths below still exist.
- No whole-suite performance improvement is established by these experiments.

Historical investigation follows. The iteration 2 prototype below is superseded
by this handoff and must not be interpreted as completed production work.

## Baseline

Three successful GitHub Actions runs showed check-step durations of 4m15s–5m49s.
Individual check timings overlap and include shared dependencies; they cannot be
added to predict wall-clock savings.

| Check | Observed duration |
| --- | --- |
| ARM64 image | 64–116s |
| AMD64 image | 50–89s |
| Backend tests | 56–63s |
| Module contracts | 41–58s |
| SDK generation/staleness | 39–56s |

Evidence:

- [PR run](https://github.com/ryandens/agents/actions/runs/42741837347)
- [Dependency-update run](https://github.com/ryandens/agents/actions/runs/42740800747)
- [Main run](https://github.com/ryandens/agents/actions/runs/42740729792)

OpenGrep's report-export invocation adds 23–32s after the suite. Its session cache
and random scan key deliberately force a second scan in the new session. The main
run also spent 32s exporting the already-built image, including fresh policy gates.

A local frontend check on the pinned beta.25 engine spent 3m26s in `serveModule`
before dependency installation. It was interrupted; this is not a completed cold
or warm build benchmark. Container operations before the policy install showed
cache hits. The host PATH CLI was beta.11: use `nix develop` consistently.

## Iterations

### 1. Share the authoritative frontend build

- [x] Extract a shared, filtered production Docker build context.
- [x] Have `frontend-dist` export `/src/out` from the Dockerfile `frontend` stage.
- [x] Keep its fresh frontend Socket gate and the existing blocked-policy contract.
- [x] Verify frontend build, module contracts, both images and generated clients
      through the full GitHub Actions check suite for PR #569.
- [ ] Compare an unchanged repeat run and a frontend-source edit; inspect whether
      the Dockerfile frontend stage is reused by image builds.

This removes the separate native Dagger compilation path without changing the
Dockerfile's native BUILDPLATFORM frontend behavior or making image checks optional.

### 2. Scan OpenGrep once per CI run

- [x] Use native CLI selection to avoid the duplicate CI check; the mandatory
      report/export/policy steps run the full-source scan with fresh rules.
- [x] Preserve SARIF export after findings and unrelated application failures,
      scanner-error failures, and GitHub upload failure behavior.
- [x] Verify one real scanner execution, valid SARIF, and failure cases in PR #570.

Do not remove the per-session scan key or cache mutable registry rules indefinitely
to avoid duplicate work. CI enforces the report's policy result instead of running
both the check and the report in separate sessions. Local/release checks stay full.

### 3. Narrow function cache invalidation

- [ ] Separate the random Socket policy key from deterministic function receiver
      state, keeping explicit fresh gates at every workload entry point.
- [ ] Pass filtered source inputs to deterministic operations so unrelated edits
      do not invalidate their function results.
- [ ] Exercise newly blocked policy against an otherwise warm workload and prove
      all image/export/publish, frontend, backend, CLI and smoke gates still apply.

The current key invalidates application function results, but normal container
operations below those functions can still be cached. Measure orchestration savings
separately from package-download and compilation savings.

### 4. Benchmark frontend filesystem caching

- [x] Persist `.next/cache` with a locked Dockerfile cache mount; `/src/out`
      remains a normal output directory. Local benchmark passed; full CI pending.
- [x] Check the pinned Next.js version's Turbopack production filesystem cache.
      The bundled 16.4.5 docs and runtime enable it by default since 16.3.0; the
      online docs fetched during this iteration still describe an older opt-in.
- [x] Compare empty-cache, unchanged and edited-source builds and check output
      integrity locally; full-suite/image validation remains pending.

References: [Next.js CI caching](https://nextjs.org/docs/app/guides/ci-build-caching)
and [Turbopack filesystem caching](https://nextjs.org/docs/app/api-reference/config/next-config-js/turbopackFileSystemCache).

### 5. Verify engine persistence and execution overhead

- [x] Investigate local `serveModule` latency with verbose traces and the pinned
      CLI/runtime, without clearing or restarting a shared engine as a shortcut.
- [ ] Verify actual cross-job cache hits in CI; the Cloud token alone is not
      evidence that ephemeral GitHub runners restore build layers or cache volumes.
- [ ] Evaluate persistent-engine options only after confirming cache misses.
- [ ] Benchmark `-j 2` versus higher concurrency on suitable runner resources;
      retain both architectures and measure emulation separately.

## Validation and progress

Record each iteration's changes, commands, outcomes and limitations here. Do not
claim a speedup from source inspection alone. Run targeted checks first, then the
full suite when the local engine permits meaningful validation. No deployment or
publication is needed for these iterations.

### Iteration 1 implementation

Added `_production_source` in `.dagger/src/agents_ci/__init__.py` and reused it in
`frontend_dist` and `image`. `frontend_dist` now awaits its existing fresh Socket
gate and exports the Dockerfile's `frontend` stage. The production Dockerfile,
image policy gates and frontend lint/test containers are unchanged. Updated the
pipeline guide to describe the shared build path.

Passed:

- `.venv/bin/ruff check .dagger/src/agents_ci/__init__.py`
- `.venv/bin/ruff format --check .dagger/src/agents_ci/__init__.py`
- `git diff --check`
- AST comparison against HEAD: module function signatures, return types and
  decorators are unchanged, so this patch does not change the generated API.
- The existing `AgentsCi._assert_policy_gates()` contracts, run on the host using
  the vendored SDK and generated clients. Only `Query.default_platform` was stubbed
  with `unittest.mock.AsyncMock`; the contracts passed for both `linux/amd64` and
  `linux/arm64`. This verifies blocked workloads stop at their policy gates; it does
  not replace a real build or the remaining scanner/module contracts.

Runtime validation remains pending:

```sh
nix develop --no-write-lock-file --command dagger check \
  --generated=false --check frontend-build --check module-contracts \
  -j 2 --progress plain -vv
```

This stalled while serving `/dagger/socket-firewall` on the shared beta.25 engine
and on a fresh, dedicated beta.25 engine. The isolated run was interrupted after
3m34s in the selected checks; its trace reported waiting on `Host.directory` during
`serveModule`. No application install or compilation was reached. This reproduces
the blocker independently of the shared engine's cached state, without establishing
its root cause. The temporary engine and its dedicated cache volume were removed;
the shared engine and cache were preserved.

Diagnostic logs remain local at `/tmp/agents-dagger-performance-iteration1.log`
and `/tmp/agents-dagger-performance-isolated.log`. Dependencies for the host
contract check were prepared using Socket-protected `sfw uv run`; the final test
ran offline. No SDK, engine or lockfile pins changed.

### PR and validation follow-up

Opened [PR #569](https://github.com/ryandens/agents/pull/569) from the isolated
worktree `/tmp/agents-dagger-frontend-pr`. The full discovered check suite passed
in [CI run 42745290414](https://github.com/ryandens/agents/actions/runs/42745290414),
including frontend build, both image architectures, module contracts and generated
staleness checks. PR #569 has been merged. The check step took 4m53s; this single
run is not evidence of a
speedup against the earlier baseline. Security report exports, uploads and policy
steps also passed, as did Promptfoo.

The local upload bottleneck is now identified. The isolated-engine verbose trace
shows `Host.directory(path: repositoryRoot, exclude: [".git"])` during the nested
`serveModule` call, then 3m32s traversing `.claude` before reaching `.venv`. Local
sizes were 12 GB for `.claude`, 185 MB for `.venv`, and 1 GB for frontend dependencies.
The pinned engine's `hostTreeModuleSource` implementation imports the entire host
context with only `.git` excluded, confirming this bypasses workspace ignores on
that path. The current upstream implementation still has that unfiltered import.
Adding workspace ignore patterns alone therefore will not resolve this call.

Engine source:
[pinned module_tree.go](https://github.com/dagger/dagger/blob/a45241b2/core/schema/module_tree.go).

A full local suite from the clean 9.5 MB PR worktree progressed
past nested module loading into real Socket installs, frontend tests, module
contracts and image construction. It was stopped after the complete CI suite
passed, avoiding more local cross-architecture emulation; it is not a completed
local suite. The original checkout's local files and caches were preserved.

### Rejected iteration 2 prototype: filtered check session and shared reports

Implemented `scripts/dagger_check.py` using Dagger's supported raw GraphQL API
under `dagger api with-session`. It applies the configured excludes explicitly,
honors Git ignores, and constructs a Directory-backed Workspace in memory before
discovering all Check artifacts. Each check is synchronized once, with failures
aggregated while the remaining checks continue. No temporary checkout, generated
client patch, or extra Python dependency is required.

Added `just check` for local use and switched CI and release validation to this
runner. CI exports both reports from that same workspace and API session after
checks finish. Successful exports set GitHub step outputs; uploads and explicit
policy steps still run after failed application checks. Each report export is
attempted independently. OpenGrep retains its fresh per-session scan key and
mutable-rule refresh; no cross-session scan caching was introduced.

Validation so far:

- The prototype discovered exactly the original 20 checks, including generated
  staleness checks, from the original checkout in 7.6s. Its snapshot excluded
  `.claude` and `.venv`; the filtered upload was approximately 10 MB.
- The finished runner completed the real module contracts in 57.7s from the
  original checkout with its 12 GB `.claude` directory intact. The old nested
  upload had been interrupted after 3m34s without reaching application work.
  This is evidence of removing the upload bottleneck, not a whole-suite speedup.
- Added 11 host unit tests covering failed findings, continued checks and exports,
  independent export failures, missing/unknown selections, missing ignores,
  HTTP/GraphQL failures, and rejection of redirects. They are also a newly
  discovered `check-runner-test` check, bringing the normal suite to 21 checks.
- Real module contracts, runner tests, workflow validation and Datadog passed.
- An initial real OpenGrep finding in the new transport caused the run to fail
  while both valid SARIF reports still exported. Replaced general URL handling
  with a fixed loopback HTTP connection; both scanner policies then passed.
- A successful real run passed the scanner, workflow and runner checks and
  exported both valid SARIF 2.1.0 reports in 43.7s. The engine log for trace
  `3091a3fab088caa88ac14e633c7f2760` contains exactly one real OpenGrep scan process
  start, proving that its check and report export shared the scan. Both exported
  policy exit codes were zero.
- Ruff lint/format checks and `git diff --check` passed.

This prototype is superseded by the handoff above. Iteration 2 remains open for
a native Dagger implementation. Keep subsequent cache invalidation and compilation
cache changes separate. No merge or deployment is part of this work.

### Resumed iteration 2: one native CI scan

The accepted implementation keeps direct Dagger CLI calls. CI's batch uses
`dagger check -j 2 --skip 'dag://?check=opengrep' --progress report`; the existing
OpenGrep report export runs once and its required policy step reads the same
`exit-code` that the check would enforce. Local and release validation retain the
full unfiltered `dagger check` suite. There is no new runner, Just recipe, helper
script, module API, SDK pin or cross-session caching change.

This deliberately removes a duplicate invocation rather than trying to reuse a
mutable-rule scan across sessions. The report-export failure still fails the job;
findings/scanner errors still fail policy, upload failures still fail the job, and
`!cancelled()` keeps report processing available after unrelated check failures.
The local unfiltered nested-module import remains a separate upstream issue:
current upstream `hostTreeModuleSource` was rechecked and still excludes only
`.git`. No engine upgrade is proposed without a verified fix.

Validation before push:

- Native discovery returned 20 default checks and 19 with the CI selector. Set
  comparison confirmed that only `dag+check://?check=opengrep` was excluded; all
  image, application, generated-code, Socket and smoke checks remain selected.
- Native `actionlint` and `module-contracts` checks passed (37.2s overall). The
  existing module contracts cover active findings, suppressed findings, fatal
  scanner statuses and missing reports, as well as fresh-policy gates.
- `git diff --check` passed. No new tests mirror the one-line workflow selector.
- Docker Desktop had been stopped; it was started for this validation. The shared
  engine and cache were preserved.

Full GitHub Actions validation and real report export remain pending. The previous
23–32s second-scan baseline does not translate directly into wall-clock savings:
checks overlap, and this change keeps the report scan while removing the batch
scan. Measure the complete run after CI finishes; do not claim a speedup yet.

## Native CI prototype (November 11, 2026)

User approved implementing the combined execution/report operation as a native
Dagger module function. PR #570 now invokes `dagger api call ci export` once.
The module discovers checks using native Artifacts/Check APIs, limits concurrency
to two, records pass/error outcomes, and resolves both report directories through
the same filtered Workspace. Following GitHub steps consume saved files only.
No Just recipe or standalone host runner is involved.

Validation so far:

- Native discovery still lists exactly the original 20 checks. Ruff and actionlint
  pass. Local/release `dagger check` is unchanged.
- Focused success run exported status 0 and valid Datadog/OpenGrep reports:
  [trace a294b7f](https://dagger.cloud/ryandens/traces/a294b7fcedb6d6760ed40d09b80e8e76).
- Temporarily inserting an invalid Renovate option made the selected Renovate
  check fail while OpenGrep passed. Export completed with both valid SARIF files
  and saved overall status 1. Original configuration was restored in `finally`.
  [Trace 379b4538](https://dagger.cloud/ryandens/traces/379b4538a3395c4a8952f86ec547343d)
  expanded with `dagger cloud traces view -vv` contains exactly one
  `withExec opengrep scan` and one `OPENGREP_SCAN_RUN` value; report resolution
  reused that scan and completed in 0.5 seconds.
- Full GitHub CI passed, including saved-status enforcement and both SARIF uploads, at
  [run 43151330039](https://github.com/ryandens/agents/actions/runs/43151330039).
  Do not treat the earlier skip-selector CI success as validation of this
  implementation.
- A temporary Datadog report exception exported overall status 1, its error, and
  a valid OpenGrep SARIF report. The original module source was restored in
  `finally`. [Trace a69c1908](https://dagger.cloud/ryandens/traces/a69c1908b7c943938f2758a5d558da01)
  confirms one report failure does not prevent the other report from exporting.

The CLI export intentionally returns success when captured check outcomes fail;
`reports/exit-code` is the authoritative gate. Execution/export failures still fail
the invocation. GitHub uses `!cancelled()` plus file existence to upload available
SARIF after failures, and export uses `--wipe` to avoid stale reports.

### Review against official Dagger guidance

Checked the current 1.0-beta documentation and the pinned generated client:

- [Python SDK](https://docs.dagger.io/reference/sdks/python/) explicitly supports
  async module functions, `asyncio.gather`, Workspace inputs, and filtered reads.
- [Check API](https://docs.dagger.io/reference/api/check/) supports `sync` to retain
  a result and `pass`/`error` to inspect it. This implementation uses those native
  checks rather than converting application failures into successful checks.
- [Checking](https://docs.dagger.io/using/checking/) recommends `dagger check` as
  the default CI entry point. Our report-producing aggregate is a repository
  adaptation, not an officially recommended replacement. It deliberately exports
  failures as data; callers MUST enforce the exported status. GitHub does so.
- [Workspace API](https://docs.dagger.io/reference/api/workspace/) provides
  `configRead(effective: true)` for selected environments and user overrides.
  The prototype instead parses the raw root TOML, then constructs a synthetic
  workspace. This is a portability limitation: selected environments, user config,
  alternative config paths and Git metadata are not automatically preserved.
  Current CI uses the default root config and all 20 checks pass, but do not
  present this function as fully equivalent to every `dagger check` configuration.
  Before broadening reuse, preserve effective configuration through native APIs
  and add a selected-environment contract; avoid more handwritten config logic.
- `Artifacts.asChecks` does not apply command filters itself, per its
  [API reference](https://docs.dagger.io/reference/api/artifacts/). Our explicit
  check selection is intentionally narrower than the native CLI's full flag set.
  Keep that scope documented; do not grow a parallel CLI filtering framework.
- `cache="never"` affects only the aggregate function result, not cached build
  operations. Session caching could be sufficient for the aggregate; the existing
  fresh scanner/Socket contracts must remain intact whichever policy is used.

Assessment: native composition is valid and scan reuse is proven. The main costs
are the explicit saved-status contract and the repository-specific workspace
workaround, rather than `asyncio.gather` or returning a Directory. PR #570 subsequently merged;
configuration portability remains a follow-up before broader reuse.

## Frontend build-cache benchmark (November 11, historical)

The frontend Docker stage caches pnpm downloads but currently writes Next.js's
compiler cache into a disposable image layer. A source edit invalidates that layer.
Evaluate a BuildKit cache mount at `/src/.next/cache`, scoped to this application's
frontend and locked against concurrent writers. Keep `/src/out` outside the mount
so static exports and production images retain complete output artifacts.

Use the pinned production Dockerfile via direct `dagger api call frontend-dist`.
Do not clear shared engine caches. An unused benchmark-only cache ID can establish
an empty compiler cache without deleting anyone's data. Compare baseline and cache
mount builds on the same engine, including an unchanged repeat and a small visible
source edit. Separate fresh Socket gate cost and whole-invocation time from the
actual `pnpm run build` duration. Do not claim CI-wide speedup from one local run.

### Local results (November 11, 2026)

Same local persistent Dagger engine, Next.js 16.4.5, native frontend build platform.
No shared caches were cleared. The new `agents-nextjs-build` cache ID was unused
before this test. The control and warm edits add equivalent hidden marker text
beside the same Chat component; both temporary edits were restored afterward.

| Run | Entire CLI invocation | Docker `pnpm run build` | Turbopack compilation |
| --- | --- | --- | --- |
| Control source edit, no cache mount | 22.29s | 5.2s | 1863ms |
| Empty cache mount, original source | 23.70s | 6.3s | 2.3s |
| Unchanged repeat, same mount | 13.30s | reused layer | not executed |
| Source edit, warm mount | 19.21s | 2.8s | 544ms |

The control source edit and warm-cache edit show a 2.4-second build-step reduction
and 3.08-second whole-invocation reduction in this single sample. An empty mount
adds work to serialize the compiler cache; unchanged builds already benefit from
ordinary layer reuse. This is a modest source-edit improvement, not evidence of
faster cold CI runs or cache persistence between fresh GitHub runners. Socket
checks remain fresh in every invocation. Downloads/base-image initialization made
the first preliminary run take 2m10s; exclude that run from the warm comparison.

Trace evidence:

- [Control source edit](https://dagger.cloud/ryandens/traces/f8a5b6e43928cb8a4cc040567c311622)
- [Empty cache mount](https://dagger.cloud/ryandens/traces/3d5f0e5783370b220aa2a8b22d4660cd)
- [Unchanged repeat](https://dagger.cloud/ryandens/traces/b8834dad0c63781e0a212ac27bc5f73c)
- [Warm source edit](https://dagger.cloud/ryandens/traces/93394cff382a5a971acc88b9ecdedb32)

All exported files from the unchanged repeat were byte-identical to the first
cached build. The warm edit's marker appeared in `index.html` and was absent from
the unedited output. Both cold and warm outputs included the fitness shell,
service worker, web manifest and static assets; `.next/cache` was not exported.
The mount is locked to serialize concurrent writers. Full CI must still validate
both production architectures, smoke and policy contracts before merging.
