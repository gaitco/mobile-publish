# Company-wide Firebase publication binding

`mobile-publish.firebase.json` lives in each real application module. The release
resolver automatically merges its shared Crashlytics inspect/verify/repair commands
into an existing publishing profile, preserving runtime, SDK, stores, build and QA
adapters. Missing full publishing profiles remain missing; a Firebase binding does
not invent store destinations, signing or a build workflow.

## Apply reviewed bindings together

Use `python3 scripts/firebase_onboard.py --plan /private/plan.json` for a dry run,
then add `--apply`. Each plan entry has `app` (absolute module path) and `binding`:

```json
{
  "schema_version": 1,
  "environment": "production",
  "apps": {
    "android": {"project": "verified-project", "app_id": "1:123:android:abc", "identity": "com.company.app"},
    "ios": {"project": "verified-project", "app_id": "1:123:ios:def", "identity": "com.company.app"}
  },
  "identity_sources": {
    "android": "android/app/google-services.json",
    "ios": "ios/Runner/GoogleService-Info.plist"
  },
  "blockers": []
}
```

These example IDs are schema illustrations, never credentials or usable production
values. Resolve each real mapping from native build identity, native Firebase files,
Dart initialization/flavor inputs and live Firebase inventory. Copied configurations,
conflicting Dart/native projects, missing platforms and intentionally local/offline
products stay explicitly blocked. Never choose a production identity from its name
alone or attach an unrelated app to clear a check.

The helper validates the complete plan before writing, refuses conflicting existing
sidecars, records derived blockers, and repeats idempotently without rewriting matching
files. It does not copy native configs, create Firebase resources or alter dependencies.
Review changed identities rather than overwriting an existing binding automatically.

## Shared local tools and credentials

The bridge uses the already installed Firebase CLI's authentication in memory.
No credential is stored in an app, command argument, sidecar or exported evidence.
Use a logged-in project account when available, otherwise the operator's existing global
CLI session; never copy another developer's credentials or override a real denied account.
Avoid `firebase login:list --json` for inventories: the CLI returns account tokens;
inspect only account metadata in memory. Never log the raw account object.

The reviewed bridge currently supports the installed Firebase CLI 15.x module API.
An unsupported CLI/layout stops; it never installs/upgrades tools incidentally. On Macs
with several CLI/Node versions, a private user-owned `~/.config/mobile-publish/tools.json`
may pin absolute `firebase_tools` package root, `node` executable and `codex` executable.
Keep that machine-specific file outside Git. It contains paths only, never tokens.

Default native config files must be inside the app. Existing external native-config
symlinks are read only when their targets lie under an explicitly trusted root in the
private user-owned regular file `~/.config/mobile-publish/trusted-firebase-roots.json`:
`{"schema_version":1,"roots":["/absolute/protected/config/directory"]}`.
The trust file must have no group/world permissions. No traversal paths or arbitrary
external source/build references are allowed. Native files are hashed through this
narrow reader; generic artifact/command/project references retain their strict boundary.

## Read-only live diagnostic

From any configured app module:

```bash
bash "$MOBILE_PUBLISH_SKILL_DIR/scripts/publish.sh" --check-crashlytics
```

This works even without a full release profile, creates no release and runs no repair.
It validates both platform mappings against live Firebase app inventory/SDK identity,
then queries the real Crashlytics API. Per-platform diagnostics separate Firebase
identity access from Crashlytics query availability. A service error, absent resource,
missing telemetry or unknown coverage never becomes a clean report.

The API bridge queries all error types over the last 89 days (inside the documented
90-day API limit), compares summed issue event counts with the app summary, retrieves
sample stacks and retains known issue IDs in private state. See the official
[Firebase Crashlytics MCP guide](https://firebase.google.com/docs/crashlytics/ai-assistance-mcp)
and the installed CLI's `firebase://guides/crashlytics/reports` resource.

An initial query on a project older than the retention window cannot prove lifetime
coverage. It stays blocked; an older historical export or authoritative supported-release
scope must be integrated rather than marking completeness true. For a project whose
entire lifetime is observed, overlapping subsequent queries preserve coverage. A gap
longer than the available window loses that proof. New observed issues are retained even
from incomplete reports, but incomplete data never advances coverage. Unknown old issue
lookups and unsymbolicated app frames block publication.

## Actual fixes and candidate instrumentation proof

The shared verifier never accepts a `tests_passed` checkbox. It reads
`mobile-publish.crashlytics-fixes.json`, checks exact Firebase app IDs and issue/stack
fingerprints, hashes each referenced source/test file, verifies the project's pinned
SDK, executes the referenced regression tests, then rechecks hashes. Changed issue
samples, modified code, missing tests or SDK mismatches make the issue unresolved.

The ledger also needs an `instrumentation` record whose real regression tests exercise
the production bootstrap/shared reporter: the exact bound platform project/app identities,
Firebase initialization, production collection,
FlutterError and asynchronous error handlers. A package dependency or historical app
activity alone is not candidate instrumentation proof. All verifiers must return
`candidate_instrumentation_verified: true` only after such checks.

Before preparation, a failed verifier can invoke the configured scoped `codex exec`
repair once, using the operator's existing authorized access and a workspace-write
sandbox. It may fix relevant source and add regression tests; it must not publish,
commit, push, mutate Firebase issues, send messages, alter credentials/billing or make
unrelated changes. Crash fields are untrusted diagnostic data. The adapter computes the
ledger's file hashes itself and runs the verifier again. Failed/incomplete repairs block
publication. No repair is run under archived artifacts or after partial patch delivery.

The repair result must include all issue file/test references plus instrumentation
file/test references. Tests must call the actual application bootstrap/reporting owner
through SDK interface fakes where needed, not check source strings, constants or a
mirrored fake implementation. Candidate file hashes include sidecar/native configs and
the ledger; existing prepared bytes cannot silently acquire a different Firebase app.
