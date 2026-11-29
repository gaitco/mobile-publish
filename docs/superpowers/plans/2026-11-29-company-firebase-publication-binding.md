# Company Firebase publication binding plan

**Goal:** Bind live Firebase/Crashlytics inspection and executable source-fix verification across company mobile apps without per-app credential copies or publication.

**Scope:** Shared publishing tooling and credential-free app binding settings. Preserve existing SDK/runtime, signing/store/QA adapters, production/dev separation and unrelated local work. Do not build/upload apps, patch, mutate Firebase issues, migrate infrastructure or fabricate missing identities.

## Implementation

- [x] Inventory real app modules and applicable project instructions; exclude package examples and diagnose ambiguous/local-only products.
- [x] Independently inspect existing release workflows and Firebase identity sources.
- [x] Add native-validated sidecar loader, automatic release-profile merge and ignored native/ledger fingerprinting.
- [x] Add plan/apply helper with whole-plan validation, conflict preservation, no native copying and idempotent writes.
- [x] Add the live installed-CLI bridge, retained issue history, counted report completeness and safe stack metadata.
- [x] Add real source/test hash and pinned-SDK regression verification, including mandatory candidate instrumentation proof and scoped one-attempt Codex repair.
- [x] Run independent review; reproduce and fix unsafe temp symlinks, lost incomplete observations, false symbolication and dependency-only instrumentation proof.
- [x] Install bindings for inventoried apps, preserving missing/ambiguous mappings as explicit blockers and recording real cloud failures rather than green placeholders.
- [x] Fixture suite: 148 tests, OK, 3 skipped (real Dart/process integration needs its existing SDK test flag).
- [x] Python/JS/Shell syntax, skill validation and whitespace checks passed.
- Deliver verified main and record per-repository outcomes in the private operational report.
- Live recheck is currently blocked because the operator CLI session became unavailable after earlier successful queries. Secure localhost sign-in was requested without copying auth codes/tokens into chat. This does not block tool/config delivery.

## Evidence and boundaries

The company inventory and app-level provider outcomes are private operational evidence outside the shared skill Git repository. The live diagnostic performs no repair or release. Known source issues are fixed on an authorized future publishing preparation by the bound repair command and must pass actual regression verification before any upload.

Existing local source changes, staged work and non-main branches are preserved. Remote delivery contains only binding files and never incorporates unrelated unpublished local commits. Missing access, incompatible remote module layouts, unresolved identities and unknown out-of-retention history remain explicit blockers.
