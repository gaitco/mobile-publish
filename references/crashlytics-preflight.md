# Crashlytics preflight — every store release and OTA patch

Complete this before release preparation or OTA dry runs, then refresh immediately
before the first publication. It applies even when the requested change is unrelated
to crashes. A release deadline or existing prepared artifact does not waive it.

## Resolve coverage from the actual app

Match the intended environment/flavor, Android package and iOS bundle identifiers to
their Firebase project and Firebase app IDs using the project configuration and live
Firebase inventory. The two platforms may use different projects. Do not assume the
currently selected Firebase project belongs to this app. Never query a different app
and report a clean result for the target.

Use connected Firebase Crashlytics tools when available: discover report/issue/event
tools, get the issue reports, inspect issue details and sample events/stack traces.
Otherwise use the existing authorized Firebase console or supported read-only API/export.
Discover the current tool schema/help before calling it; do not invent a REST endpoint.
Respect the user's browser preferences and use authorized access without exposing secrets.

For shared executable adapters and automatic scoped repair, use
[Firebase integration](firebase-integration.md). Preserve the API retention limit and
report unknown older history explicitly; never claim completeness from a recent window alone.

Cover both platforms, production versions still supported (including the exact OTA
baselines), and fatal, nonfatal and Android ANR issues where reported. Start with the
last 30 days and expand through the supported releases' lifetime for still-open issues;
include regressed/reopened issues and unresolved backlog outside the recent window.
Record UTC query times, time range, version filters, pagination and coverage limits.
Inspect events after any earlier claimed fix. If the source cannot expose the required
history or issue categories, record that gap and block publication rather than infer zero.

No registered app, missing permissions, unavailable data, an uninstrumented production
app or missing symbols preventing diagnosis is a blocker, not evidence of no crashes.
Repair project-scoped configuration/symbol upload where authorized; otherwise report
the exact missing access/evidence. An empty complete query is valid only after verifying
correct app/environment, functioning reporting and full relevant issue coverage.

## Fix and verify before publishing

Keep a compact release record: project/app/platform, issue ID and state, affected
versions/users, last occurrence, root cause, fix revision, regression/runtime evidence,
and disposition. Keep raw events, personal data and credentials out of Git/chat.

For every outstanding issue relevant to the supported production app, inspect real
stack traces/events, trace the shared cause and affected callers, implement the smallest
complete fix, and run meaningful regression and relevant runtime tests. Prioritize
fatal/ANR and widespread failures, but do not silently defer nonfatal issues. Check
repeat occurrences and alternate paths, not just the first sample. Apply the same rule
to a newly discovered issue before continuing publication.

An issue already fixed in the candidate needs code and test evidence, including why
its affected versions/events predate the fix. An obsolete unsupported version or
proven duplicate may be classified with explicit evidence; neither classification is
a waiver for an unresolved issue on supported releases. Unexplained events stay blocking.
Do not suppress reporting, swallow errors, delete events or mark an issue resolved
merely to clear the gate. Changing Firebase issue state is not the repair and is not
required to pass. Preserve honest remote status until the fix's actual rollout is known.

Crashlytics will retain reports from older installations after a fix. The pre-upload
requirement is verified root-cause remediation in the candidate, not zero historical
reports or proof from an unpublished build. Report post-rollout observation separately;
never claim the fix is confirmed in production solely from local tests.

## Bind evidence to the candidate and delivery

Record preflight evidence with the release's existing durable private record, bound to
source revision, app IDs, environment, versions/baselines and intended destinations.
After fixes, rebuild/reprepare from the corrected source and invalidate stale artifacts.
For OTA, repeat both Android and iOS dry runs and native/asset comparisons: a native,
plugin or asset fix may require a store release; never force an incompatible patch.
An explicit patch-only request remains blocked when that fix cannot be patched.

Before each resumed transfer, verify the same source and refresh live issue coverage.
New relevant issues require remediation and new candidate verification. If one store or
patch has already accepted bytes, preserve that result, report partial publication and
resolve the outstanding path without blindly repeating accepted uploads.

Publish only when every relevant outstanding issue has a verified fix in this candidate
or an evidenced already-fixed/obsolete/duplicate disposition, both platforms are covered,
and all existing analysis, test, signing, quota and compatibility gates also pass.
Include the reviewed/fixed issue IDs and remaining verification limits in the work record.
