# Executable Crashlytics and second-patch gates

The publishing entrypoint now enforces these gates in Python. Missing adapters fail
closed; there is no skip-Crashlytics flag. The previous unreviewed legacy builder
cannot register a Shorebird baseline or prepare store artifacts. Batch publishing
also uses the coordinator, not arbitrary APK uploads.

## Project integration

Prefer the shared [Firebase app binding](firebase-integration.md) for company apps:
`mobile-publish.firebase.json` supplies real inspect/verify/repair adapters automatically.
Existing build/QA/store decisions stay in the release profile.

Extend the existing `mobile-publish.release.json` with `crashlytics` and, for OTA,
`ota`. These are reviewed project tools, like existing store status/signature/QA
adapters. They must perform real authorized queries and tests, not echo a success
JSON or read an unchecked operator assertion. Resolve available CLI/API/export or
trusted CI access for the app; the shared script cannot directly invoke an agent's
MCP connector, invent arbitrary source fixes or create missing Firebase exports.
If an app has not integrated the adapters, publishing stops with a configuration
blocker. Do not configure unrelated apps as part of a skill update.

All adapter commands are argv arrays with `{request}` and optional `{skill}`
placeholders, executed from the app module with protected existing credentials.
Output is captured and suppressed; evidence commands emit exactly one JSON object.
The request file is private and outside the app's source tree. Never emit raw
Crashlytics events, personal data, secrets, signed URLs or Firebase tokens.

### Crashlytics configuration and evidence

`crashlytics` has these fields:

- `apps`: exactly `android` and `ios`, each with `project`, Firebase `app_id` and
  package/bundle `identity`. Registered store identities must match.
- `inspect`: live read-only query command, following [coverage and remediation](crashlytics-preflight.md).
- `verify`: command checking root-cause fixes and running/reading meaningful tests
  for every returned issue, bound to this exact candidate.
- Optional `repair`: reviewed, noninteractive project remediation command. It gets
  one attempt before preparation, then must pass a fresh inspect/verify cycle.
  It may change source, but cannot change version, SDK, policy or release context.
  It is never run during prepared-artifact transfers or partial OTA delivery.

`{request}` contains the resolved release, a fresh random `nonce` and `firebase_apps`.
The inspector returns `source`, `nonce`, `environment`, Unix-seconds `checked_at`
from this invocation and `apps` with both platforms. Each app repeats its exact
`project`, `app_id`, `identity` and includes:

```json
{
  "complete": true,
  "reporting": true,
  "symbolicated": true,
  "supported_versions_complete": true,
  "categories": ["fatal", "nonfatal", "anr"],
  "issues": [{"id": "issue-123", "kind": "nonfatal"}]
}
```

For iOS, `categories` is `fatal` and `nonfatal`; Android also requires `anr`.
Completeness includes pagination, supported versions, regressions and outstanding
backlog, not just recent events. Missing access/reporting/symbols/history is not
an empty successful query.

The verifier receives that same request plus `crashlytics` (the inspected report).
It returns `source`, `nonce`, `candidate_instrumentation_verified` and `results`,
exactly one per platform/issue pair. Candidate instrumentation must be proven by real
startup/collection/error-hook regression checks; dependency presence alone is insufficient:

```json
{
  "platform": "android",
  "issue_id": "issue-123",
  "disposition": "fixed",
  "root_cause_ref": "fix-123",
  "evidence_ref": "regression-123",
  "tests_passed": true
}
```

Allowed dispositions: `fixed`, `already_fixed`, `obsolete`, `duplicate`. The first
two require passed tests. The last two require genuine evidenced triage; a supported
unresolved failure cannot be classified away. References are opaque work-record/test
IDs. Unknown/duplicate/missing results block publication. No issues means an empty
`results` array after a verified complete live query.

The coordinator binds checks to the source snapshot and refreshes before preparation,
resumed transfers and **each actual store/patch upload**. It stores only allowlisted
issue IDs/platforms and check time/source in the private journal. A later issue blocks
the remaining transfers while preserving already accepted ones. Source repairs require
new preparation; the script never changes source underneath an archived artifact.

### OTA configuration and evidence

`ota` has exactly `baselines` (Android and iOS exact `version+build`), `track: stable`,
`history`, `dry_run` and `publish` (platform → argv arrays), `rollover_check` and
`allocate_release`. Reviewed build/QA/store adapters remain required for follow-up.
Production OTA is the supported executable path; test-track publication needs its
separate existing workflow and must not be counted as a production patch.

Every OTA request includes `source`, `nonce`, `environment`, `baselines`,
`patch_track` and `shorebird_app_id`. Read-only evidence repeats them, using
`track` and `app_id` for the last two names.

- `history` queries complete remote history and returns `complete: true`, plus
  `platforms: {android: [...], ios: [...]}`. Each patch has a unique string `id`,
  `state` (`published`, `rolled_back`, `failed`), `track` and `source` snapshot hash
  when known. Bind source through the trusted publishing record if the remote API
  does not expose it; do not guess. Unknown/in-flight history blocks mutation.
  Published/rolled-back stable patches count; dry runs and failed/test patches do not.
- Each `dry_run` performs the real patch dry run for its exact baseline/SDK/flavor,
  tests and runtime checks. It additionally returns `platform`, `compatible: true`,
  `native_changes: false`, `asset_changes: false`, `tests_passed: true`,
  `runtime_passed: true`. Both must pass before either patch upload.
- `rollover_check` proves all approved destinations, permissions and signing are ready
  before the second patch: `stores` matches selected stores, `publish_authorized`
  and `signing_ready` are true. Explicit `--patch-only` holds the store stage and
  does not require this store readiness proof.
- `publish` publishes only the exact checked candidate/baseline/platform/stable track.
  Its exit code is not acceptance: the coordinator always queries back complete history.
- `allocate_release` reserves a genuinely unused higher marketing version and build
  through the authoritative project allocator, then writes that version to the existing
  source of truth (`pubspec.yaml`). It cannot alter the reviewed profile or context.
  An interrupted allocator is not executed again blindly: a verified higher context
  can be adopted; otherwise the operation stops for reconciliation.

After patch two on either platform, the same process automatically allocates, prepares,
verifies and uploads through the existing store coordinator. Android and iOS must both
be approved; Shorebird runtime is preserved. Both signed store artifacts pass QA before
either transfer. Store review/promotion remain separate operations.

## Commands and recovery

```bash
# Store release: live Crashlytics gate is mandatory on both commands.
bash "$MOBILE_PUBLISH_SKILL_DIR/scripts/publish.sh" --prepare
bash "$MOBILE_PUBLISH_SKILL_DIR/scripts/publish.sh" --upload-prepared

# Compatible production patch, with automatic Android+iOS store rollover at patch two.
bash "$MOBILE_PUBLISH_SKILL_DIR/scripts/publish.sh" --operation ota_patch --publish-patch

# Explicitly requested store hold; second-patch release stays held.
bash "$MOBILE_PUBLISH_SKILL_DIR/scripts/publish.sh" --operation ota_patch --publish-patch --patch-only
```

Rerun the same OTA command to recover remote acceptance after interruption and continue
only the missing platform/stage. After a known failed transport has been inspected/fixed,
`--retry-corrected` permits the remaining bounded attempt; it does not reset the budget.
No third patch is started while rollover is pending. A completed first-patch operation
is idempotent for the same source; a later source may begin the next patch. After a
completed rollover, review the new baselines before patching them.

Private state uses the same application/environment directory and lock as store runs:
`ota.json`, private request files, and the existing durable signed-artifact journals.
Both platform histories are reconciled before mutation, including concurrent/unknown
patch detection. The local lock cannot serialize another computer: keep the existing
trusted CI concurrency rule across all publication jobs for the application/environment.
Never delete state files to evade retries or publish from an untrusted PR.

New fixes before version allocation can be reverified for the store candidate without
repatching old baselines. After store preparation, changed source is blocked: inspect
and reconcile the immutable store run before attempting a corrected release. No automatic
rollback, deletion of accepted builds or migration occurs.

Population/quota decisions remain mandatory. For an independently approved warning on
the follow-up store operation, use `--acknowledge-rollover-usage-warning`; the patch's
acknowledgement is not silently reused. Normal operations without warnings need no new
permission prompt. Upload acceptance is not public store availability.
