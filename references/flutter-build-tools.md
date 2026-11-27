# Pinned Flutter tools: SDK inheritance and font-subset hangs

Use this when a Shorebird build restores the wrong Flutter/Dart SDK, or macOS
`font-subset` children remain idle in `__write_nocancel`. Diagnose before retrying.
An active `gen_snapshot`/`analyze_snapshot` compiler is a different state; let it finish.

## Establish the toolchain before building

Resolve the existing project pin and exact release revision, then verify
`flutter --version --machine`, `command -v flutter` and `command -v dart` through the
same wrapper that launches Shorebird. Prepend the selected SDK's `bin` to `PATH` for
the entire operation. Shorebird's subprocesses and restoration `pub get` inherit it.
An inherited `FLUTTER_ROOT` must also match the resolved SDK; the helper normalizes
both variables for execution and snapshot compilation.
Preserve the runtime, compiler/engine revision, signing, defines and build flags.
Do not select the default SDK merely because its `flutter` is first on the machine.

For the affected source recognized by the bundled checker:

```bash
# SDK_ROOT is the exact resolved existing project/release SDK, not a new version.
python3 "$MOBILE_PUBLISH_SKILL_DIR/scripts/flutter_tooling.py" --sdk-root "$SDK_ROOT" --check
```

This command reads the source and repair proof; it never repairs, builds or publishes.
A known unsafe implementation fails before an expensive build. Unknown source or
a changed snapshot requires inspection, not an automatic rewrite. Scope this check
to affected toolchains; do not impose this local workaround on every future SDK.

## Confirmed failure and explicit local repair

The affected `IconTreeShaker.subsetFont` starts `font-subset`, writes stdin and waits
for `exitCode` before consuming stdout/stderr. Both pipes have limited capacity;
an unread pipe can block the child and prevent its exit. See the official
[Dart Process contract](https://api.dart.dev/stable/latest/dart-io/Process-class.html).
Sample the task-owned child and inspect the matching host source to establish this
failure. A timeout by itself does not prove it.

When the user explicitly authorizes fixing the build tools, coordinate exclusive
use of that SDK, then run:

```bash
python3 "$MOBILE_PUBLISH_SKILL_DIR/scripts/flutter_tooling.py" --sdk-root "$SDK_ROOT" --repair
```

The helper recognizes one exact unsafe source fingerprint, starts consuming **both**
pipes immediately after `Process.start`, preserves stdin, diagnostics and exit-code
handling, and rebuilds only the Flutter command snapshot with that SDK's existing
Dart and package configuration. It backs up source/snapshot/stamp outside build
outputs in a unique directory for each attempt, refuses visible active SDK processes,
verifies the revision, rolls back on failure,
and records hashes. Reapplying a verified repair is a no-op. Subsequent project
preflight checks verify the repaired source and snapshot before building.

Project wrappers should launch the build through the helper's `--run COMMAND ...`
mode. It holds a shared maintenance lock for the whole command; `--repair` needs its
exclusive counterpart, so cooperating builds and repairs cannot race. It also pins
the SDK's `bin` and `FLUTTER_ROOT` for child commands and preserves the command's exit
status. This lock
does not control arbitrary raw SDK invocations: coordinate those separately and do
not bypass the wrappers during maintenance. The process scan is an additional check,
not a claim that every unrelated command on the machine can be locked.

This is a disclosed local host-tool change. A routine upload request alone does not
authorize modifying a shared SDK. If permission is absent, finish read-only diagnosis
and explain that this tool repair needs approval. No engine/Dart upgrade, dependency
upgrade, native app change, tree-shaking change or compatibility override is part of it.
If upstream changes the implementation, review it and update the guarded repair/tests;
do not expand the fingerprint allowlist just to force a match.

## Verify and continue with the existing release workflow

Run the helper's regression tests against the resolved SDK:

```bash
MOBILE_PUBLISH_TEST_FLUTTER="$SDK_ROOT" python3 -m unittest discover \
  -s "$MOBILE_PUBLISH_SKILL_DIR/scripts" -p 'test_flutter_tooling.py' -v
```

They execute the actual SDK method's process lifecycle against a real subprocess
which fills both pipes, preserve nonzero exit/diagnostics, and compare real subset
font bytes under long paths. The unsafe source times out; repaired source completes.
Verify the rebuilt Flutter command, then an affected real build/dry run. Report the
specific tests and measured timings; do not promise a universal build-time improvement.

Keep the verified source and caches between dry run and publication when inputs and
SDK are unchanged. Do not repeatedly clean/rebuild a healthy AOT compiler. For OTA,
retain the two-platform dry-run/native/assets gate and recheck usage before publishing.
Build-tool maintenance alone never publishes an additional patch or store release.

Short paths can aid diagnosis but are not a reliable pipe fix. Do not force
`SYMROOT/OBJROOT`, synthesize missing framework plists or modify signing to work around
this hang: those changes can break archive products/links. Preserve Xcode's normal
archive structure. Do not make debugger injection or terminating unrelated processes
part of the repeatable publishing workflow.
