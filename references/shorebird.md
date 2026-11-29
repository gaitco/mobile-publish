# Shorebird: store release or OTA patch

Use the installed CLI's `--help` and existing project release workflow. Official references:
[release](https://docs.shorebird.dev/code-push/release/),
[patch](https://docs.shorebird.dev/code-push/patch/), and
[CI scripting](https://docs.shorebird.dev/code-push/ci/scripting/).
Do not upgrade the CLI, change the app's SDK, initialize Shorebird, or migrate an app's
runtime as an incidental part of publishing.

## Establish the target

Read `shorebird.yaml` from the actual Flutter module; resolve the flavor-specific app ID.
Check the intended account, exact release versions, target platforms and latest patches
against Shorebird and the stores. Android and iOS release versions can differ. Record
which installed/store release each patch will affect; do not infer this from `pubspec.yaml`
or use an unverified `latest` target.

```bash
# From the app module, substitute the exact resolved version and project flavor flags.
shorebird releases info --release-version "$ANDROID_RELEASE" --json
shorebird releases info --release-version "$IOS_RELEASE" --json
shorebird patches list --release-version "$ANDROID_RELEASE" --json
shorebird patches list --release-version "$IOS_RELEASE" --json
```

Match the original release's flavor, entrypoint, Dart defines, target architectures,
obfuscation/symbol settings, export options, signing and SDK. Restore any required
dependencies/configuration before building. Keep central credentials out of logs and Git.

Resolve that SDK's root before invoking Shorebird and prepend its `bin` to `PATH` for
the whole command, including subprocesses and restoration `pub get`. A wrapper that
executes one absolute `flutter` binary does not fix the surrounding `PATH`. If the
selected Flutter tools contain the known font-subset pipe deadlock, follow
[the checked host-tool repair](flutter-build-tools.md) before cleaning/building.
CI uses its protected Shorebird authentication (normally `SHOREBIRD_TOKEN`), not a token
checked into the project or passed as a literal argument.

`publish.sh --check-online` checks the intended app and authenticated organization/app
role through `shorebird api GET` only. The same check runs before cleaning/building and
before transferring a prepared Shorebird release. Viewer, missing or unverified access
blocks the helper without login/logout, token copying, initialization or a probe release.
An older CLI/API unable to prove the role also stops with an explicit verification gap;
use the reviewed project toolchain/CI rather than bypassing it. This check does not prove
Apple/Google/Huawei upload permissions or distribution signing.

## New store version with Shorebird

A new market release needs a new store build number. Use `shorebird release`, which
builds the update-capable runtime and registers its baseline with Shorebird. Then inspect
and upload **those exact artifacts** using the usual store transports. Registration with
Shorebird does not upload the app to Google/Apple/Huawei and does not send users a patch.

The shared `publish.sh --prepare` selects this path for an explicit Shorebird project policy
that agrees with `shorebird.yaml`, builds all selected
platforms with `shorebird release --platforms ... --flutter-version system`, and records
artifact hashes plus the Shorebird configuration. With AppGallery selected it requests
`--artifact apk`, producing APK/AAB from the Shorebird release rather than a separate plain
Flutter build. It refuses missing outputs or a failed Shorebird command without fallback.
The helper covers the simple unflavored app; inspect/use the existing project workflow
for custom SDK, flavor, entrypoint, defines or signing/export flags.

After artifact inspection, `publish.sh --upload-prepared` verifies the same runtime,
configuration and artifact hashes and transfers them without rebuilding. Keep the
preparation and upload store/track selections identical. For a custom project workflow,
pin the artifacts' SHA256 before inspection and verify it again before transfer.

For CI-only build verification, the installed CLI supports `shorebird release ... --dry-run`;
this does not register a distributable baseline. Do not upload that validation artifact as
if it were an actual registered Shorebird release. If Android registration succeeds but
iOS fails, inspect the partial release with `releases info` and finish/recover the intended
baseline; do not blindly recreate Android or claim both platforms are ready.

## OTA patch: both platforms before either upload

First complete the [Crashlytics preflight](crashlytics-preflight.md), then apply the [population/quota decision gate](shorebird-usage.md). Recheck before the
first upload after both platforms pass. A usage acknowledgement never waives compatibility.

An OTA patch changes an existing Shorebird release, not its store version/build number.
Use patch commands for the OTA stage. Store commands belong only to the separate
follow-up stage required by the second-patch rollover below.

1. Identify the intended Android and iOS baseline versions and original build inputs.
   Verify the changed source is the intended revision and keep it fixed through checks
   and publishing. Run relevant format, analysis, regression tests and runtime checks.
2. Complete a real patch build/dry run against **each** exact baseline with its original
   build flags. Inspect the full native/plugin/dependency and asset comparison output;
   source diff or Dart analysis alone is insufficient. Preserve logs/results per platform.

   ```bash
   shorebird patch android --release-version "$ANDROID_RELEASE" --dry-run
   shorebird patch ios --release-version "$IOS_RELEASE" --dry-run
   ```

3. Both dry runs, native/asset comparisons and relevant runtime checks must pass before
   publishing to either platform. If either platform fails, is incompatible, has a known
   runtime issue, or remains unchecked, publish **neither** patch. State the exact blocker,
   affected functionality and whether the failure is confirmed or the path is unverified.
   Do not bypass warnings with `--allow-native-diffs` or `--allow-asset-diffs`. Do not ignore
   mismatched build flags. Explain when a new store release or a separately scoped compatible
   patch is required. An explicit patch-only request does not authorize that replacement;
   a generic upload can use its authorized store-release path.
4. After a fix, repeat the affected checks and establish that **both** remain ready.
   Publish only the checked revision, exact versions, original flags and intended track.
   The track defaults to stable only when that matches the user's requested rollout.
   A multi-platform `patch` command is not an atomic compatibility gate: it can publish
   Android before iOS fails. Finish both dry runs first even if publishing with one command.
5. Query `shorebird patches list`/`releases info` for both exact versions and verify the
   patch IDs, active target platforms and tracks. If one upload fails, report the partial
   publication accurately, inspect remote state before retrying, and do not blindly rerun
   an already accepted patch. No automatic rollback or track promotion without scope.

CI must put both dry-run results behind a dependency gate before any publish job, using
the same source revision and original build inputs. A green Android job cannot release
while iOS is failing or pending. Hosted-runner billing problems do not waive either gate;
run the required builds locally or report that publication is blocked.

## Second-patch rollover

The executable `--operation ota_patch --publish-patch` coordinator enforces this
lifecycle; configure [reviewed adapters and recovery](runtime-gates.md) before use.
Use that coordinator for production mutations; the raw CLI commands above explain the
underlying checks and belong inside the reviewed adapters.

Owner policy (2026-11-29): after publishing the second patch for an existing baseline,
immediately build and upload a new store release for **both Android and iOS**. This is
standing authorization for those store uploads in a mobile publishing task, not for
review submission, production promotion, runtime migration or changing billing. An
explicit patch-only request, store hold or narrower current instruction takes precedence:
record the rollover as held, do not silently discard it or exceed that instruction.

Before patching, query the actual complete Shorebird patch history for each exact app,
flavor, platform, baseline and production track. Count distinct successfully published
production patches; exclude dry runs, failed attempts and test-only patches. Do not use
Git commit count, local invocation count or assume a numeric patch ID equals the count.
A rollback does not erase a previously published patch. Platform histories can differ.
If either platform has reached two published production patches, rollover is already due.
First reconcile any partial two-platform patch delivery and complete only its missing
platform after the usual gates; do not publish a third patch on the successful platform.
Then resume/create the follow-up release before starting another patch. Missing or ambiguous
history blocks a guessed patch-first decision.

For baselines with fewer than two patches, follow all two-platform compatibility gates
and publish/verify the intended patch on both. If the resulting count reaches two on
**either** platform, start the follow-up store release in the same task. The first patch
alone does not require a store release. A partial patch upload is reconciled/completed
before the follow-up; never represent Android-only success as two-platform completion.

When rollover is not explicitly held, before any OTA publication that would trigger it,
verify both approved store destinations and access/signing prerequisites for the
follow-up, and create a durable pending rollover record. If Android/iOS destinations or access are missing, stop before
publishing that second patch and report the blocker; do not invent destinations from
credentials. Preserve quota decisions for both operations; a patch acknowledgement
alone does not waive a separate store-release warning.

Use the existing private release journal/approved durable release record, keyed by app,
environment and the exact Android/iOS baseline pair. Record source revision, verified
patch history/IDs/tracks, pending/held status, intended next store version/builds,
artifact/run identifiers and per-store outcomes. After a crash or partial upload, refresh
remote history, reconcile/complete any missing patch platform first, then resume this
pending follow-up. Never republish an accepted patch, start an additional patch cycle or
repeat an accepted store upload. A second patch already published before this policy
still makes rollover due; reconcile its existing follow-up first.

Refresh Crashlytics preflight, choose a verified higher store version/build through the
project's authoritative allocator, and use `shorebird release` plus the normal reviewed
store coordinator for the new baseline and exact signed artifacts. Keep the checked fixes
in the follow-up source; reverify any intervening changes. Both platforms must pass build,
signing, artifact and QA checks before either store upload. Registration with Shorebird
alone does not complete this stage. Confirm acceptance in Play and App Store Connect;
processing, rejection or missing iOS access leaves the rollover pending with the precise
blocker and any actual partial success. No new patch to evade a pending store release.

Close the rollover only after both store uploads are verified accepted. Count patches
from zero for each genuinely new baseline; old installations and their patch history
remain intact. Store upload acceptance is not proof of public availability. Respect the
project's supported baselines and release rollout; do not retire old releases, submit
for review, promote tracks or enable mandatory updates just because artifacts uploaded.
