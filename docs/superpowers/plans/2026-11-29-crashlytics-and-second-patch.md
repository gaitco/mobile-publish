# Crashlytics and second-patch release implementation plan

**Goal:** Require Crashlytics remediation before mobile publication and follow the second Shorebird patch with Android and iOS store uploads.

**Scope:** Shared agent skill/runbooks, not an application release or a new publishing CLI. The owner requested planning and immediate implementation on 2026-11-29.

**Design:** A mandatory shared preflight applies to every publishing path, including custom CI and resumed runs. A separate Shorebird lifecycle rule links verified production patch history to a durable follow-up store release. Existing signing, quota, compatibility, store tracks and runtime boundaries remain enforced.

## Tasks

- [x] Inspect installed skill, clean Git state, upstream and affected runbooks.
- [x] Behavioral baseline: current skill lacks explicit Crashlytics inspection/remediation and second-patch rollover; it explicitly prohibits store uploads from OTA requests.
- [x] Add `references/crashlytics-preflight.md`: identity, coverage, fatal/nonfatal/ANR triage, root-cause fixes, regression evidence, refresh and blocked access.
- [x] Update `SKILL.md` and `references/shorebird.md`: route generic uploads, explicit store precedence, second-patch counting, two-platform follow-up and resumable partial failures.
- [x] Align README, release-lifecycle and project-policy references; preserve CLI operation boundaries and disclose agent-enforced preflight.
- [x] Independent read-only scenarios: missing Firebase access; active issues; first patch; second patch; asymmetric history; native-incompatible fix; failed follow-up/retry; explicit store/patch-only hold.
- [x] Validate skill, run existing Python suite, inspect diff and whitespace; commit and push the shared skill repository on main.

## Acceptance and limits

- No publication when relevant Crashlytics issues remain unresolved or coverage cannot be verified; historical events need code/version evidence rather than a promise of zero future crashes.
- Two distinct published stable patches on either intended platform trigger a new store version on both platforms, after successful patch publication on both.
- Failed follow-up remains pending and is resumed without a third patch or duplicate store builds.
- Explicit store destinations and publication holds win; no plain-Flutter fallback for Shorebird, review submission or automatic production promotion.
- Direct helper invocations are not a programmatic implementation of these new agent checks. No application files, live Firebase issues or stores are mutated by this skill-edit task.

## Verification record

Baseline reviewer confirmed both missing requirements and the conflicting OTA/store restriction. Independent forward tests covered all nine listed scenarios. Review found a held-store prerequisite conflict; it was fixed and scenarios 3/8 were rechecked successfully. Partial patch recovery now explicitly completes only the missing platform. Generic upload fallback is limited to OTA incompatibility, never failed Firebase/access/quota gates.

- `python3 -m unittest discover -s scripts -p 'test_*.py'`: 103 tests run, OK, 3 skipped (real Dart/process integration requires `MOBILE_PUBLISH_TEST_FLUTTER`).
- Skill creator `quick_validate.py`: valid; used an isolated temporary virtualenv with PyYAML because host Python lacked it.
- `git diff --check`: passed; final diff and the new preflight were reviewed.
- No publishing scripts changed. Behavioral checks validate agent instructions, not a programmatically enforced Firebase gate. No live release was attempted.
