# Executable mobile publication gates — implementation plan

**Goal:** Enforce verified Crashlytics remediation in publishing scripts and automatically run both store releases after Shorebird patch two.

**Authorization:** Owner requested implementation directly after the instruction-only skill change. This task updates the shared skill repository, not a live application, Firebase issue state or a store.

**Architecture:** Reuse reviewed argv adapters and immutable store journals. Add a live Crashlytics gate plus a durable OTA state machine under the same application/environment lock. Keep source repair before preparation; archived bytes stay immutable. Required adapters fail closed rather than pretend to query Firebase or solve arbitrary source defects.

## Tasks

- [x] Inspect and safely update clean main; trace publishing, prepared artifact, retry, policy and legacy/batch paths.
- [x] RED: missing Crashlytics adapter currently allows build. Add fresh identity/source/coverage gate, per-issue verification, bounded optional repair, and per-transfer refresh. Verify active/incomplete/stale/wrong-source evidence blocks build/upload and newly discovered issues stop remaining stores.
- [x] RED: no OTA execution mode. Add explicit two-platform production patch coordinator, verified remote counts, both dry runs, read-back acceptance, bounded retries and durable private state.
- [x] Automatically reserve higher store version, build/verify signed Android+iOS artifacts, upload both, preserve partial acceptance and resume with the existing coordinator.
- [x] RED: unknown concurrent iOS patch allows Android publication. Validate both histories before each mutation. Verify GREEN.
- [x] RED: a new fixed store candidate cannot resume pre-allocation rollover. Permit reverified store source corrections while leaving prior patch source immutable. Verify GREEN.
- [x] Exercise first/second patches, held stores, missing store access, incompatible iOS, partial patch/store failures, parent-process death after remote acceptance and allocator interruption.
- [x] Disable legacy mutation paths and route batch app-module uploads through the coordinator. Document adapter setup and trust boundaries.
- [x] Run final complete suite, compile/shell checks, skill validator and diff review.
- Deliver the verified commit to main and confirm the remote SHA; final delivery evidence is reported in the chat.

## Review and limits

Independent reviewer confirmed the cross-platform concurrency bug and absence of legacy/batch bypasses. Its reported failing test was the deliberate RED run; the same test passed after both-platform history validation was added. Follow-up store runs preserve the existing all-platform signing/QA gate, status query and transport budget. Another computer still needs trusted CI concurrency; local locks cannot become distributed locks.

No live project adapter is configured by this task. Fixture integration tests prove coordinator behavior, not production Firebase access, actual crash fixes or real store uploads. Direct third-party CLIs remain independent transports; supported publishing entrypoints enforce the gates. New app configuration requires authorized real query/verification adapters; no skip flag exists. Changed source after immutable store preparation remains blocked for reconciliation, rather than silently mixing releases.

## Final verification

- Full suite: `python3 -m unittest discover -s scripts -p 'test_*.py'` — 106 tests, OK, 3 skipped (real Dart/process integration requires `MOBILE_PUBLISH_TEST_FLUTTER`).
- Python compilation of all affected runtime modules, `bash -n` for both shell entrypoints, skill `quick_validate.py` and `git diff --check` passed.
- Process-death tests recover acceptance-before-journal and allocation-before-journal without duplicate operations.
- Additional RED→GREEN: corrected source after a failed dry run can restart all checks before any mutation attempt.
- Final diff reviewed for source/identity binding, missing coverage, both-platform gates, private durable state and existing immutable-artifact retry behavior. No live Firebase/store calls were made.
