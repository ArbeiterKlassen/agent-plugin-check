---
name: agent-plugin-check
description: Run plugin acceptance checks. Use before DSH desktop updates, Electron host maintenance or plugin restarts, and when diagnosing failed launches.
---

With 0.8.0+, use `apcheck-hosts --show-paths` for local discovery. Review the trusted installation and plan before execution. Use `--approve <reviewed SHA-256> --output <new directory>` with the same options. Never automatically approve a new digest. Keep local paths private. Read hosts.json and junit.xml, and report skipped hosts. DSH WebUI and Codex app-server drills use isolated synthetic sessions. They do not prove native desktop recovery or plugin compatibility. See docs/hosts.md.

With 0.7.0+, use the SessionDriver and a trusted host port as documented in docs/automation.md. Verify the selected installation and idle state before a restart. Stop on drafts, unexpected sessions or changed history. Keep synthetic browser drills separate from signed host observations.

With 0.6.0+, inspect local rule packs using `apcheck --rules <dir> --list-rules`. For one-time signed acceptance, follow docs/recovery.md with a verifier-controlled ticket, protected key and independent live UI adapter. Never accept plugin-supplied tickets or trust roots. Preserve the receipt. Report any unobserved host as unverified.

Use the installed apcheck command. Start with a local directory, ZIP or npm tarball and a dedicated output folder. Do not execute code from a plugin or test suite without an explicit request for trusted dynamic testing. Report skipped scope separately.

Use an approved, isolated installation of apcheck 0.5.0 or later. Check `apcheck --version` and `python -I -m apcheck --version` in the same environment. For DSH on Windows, verify the installation path and run `apcheck --electron "$env:LOCALAPPDATA\Programs\DeepSeek Harness\resources" --dsh-tasks -o <local-report>` before maintenance. A nonzero result stops the change. Audit historical logs separately with `--update-log`.

For an authorized cold-start test, use the same environment's Python with `-m apcheck.collector` and an independent UI adapter. See docs/compatibility.md. Record the main process, exact package version, visible thread and reply fingerprints, tool readiness and editable input. Do not send a message for verification. Keep the report offline. Run `-m apcheck.soak` only for an explicitly trusted test suite with bounded time and concurrency. Recovery on retry still counts as a failure.

For host compatibility, run `apcheck <plugin-dir> --fingerprint -o <identity>` before testing. Keep reports and evidence outside the release. Use `--host-evidence <trusted-records.json> --require-host <host>@<exact-version> --max-evidence-days <days>` to enforce release checks. Choose an appropriate age limit for the release. Without trusted evidence use `--require-host` alone to report missing records. The matrix checks consistency only. Never promote declarations, simulations, or a passing static scan to real-host evidence. Retain the original logs locally.

For approved maintenance use one reviewed synchronous suite with the same resources path, --dsh-tasks, --operation <stable-batch-id>, --expect-version <target>, --suite <trusted-file> and --execute. A scheduled invocation and a manual invocation must share the same batch ID. Avoid independent install, patch and restart tasks. Never generate a fresh ID on retry. Back up first. No detached programs or host restarts inside probes. Verify the installed entry after each step. On failure check pending processes, restore a verified matching backup and confirm recovery with --resolve <original-id> and the verified version only after manual checks. Do not clear the ledger.

Verify a real cold start, reopen an existing long conversation, switch away and back, and confirm the same history, sidebar entry and editable input without sending a message. Report any unverified checks explicitly.

When signed evidence is required, use the protected collector and independent verification workflow in docs/attest.md. Keep the public key, host digest and run context independent of the submitted bundle. Never fall back to unsigned records after a verification error.

Use `apcheck-desktop --reports <reports-directory>` to browse local results. Use `python -m apcheck.benchmark history <history-directory>` to inspect performance runs. For approved benchmarks, follow docs/benchmark.md, specify an explicit baseline, and keep the workload and measurement environment fixed. Report missing samples and incompatible environments separately.

Read summary and blockers first. Use apcheck-report with a fixed report path when an MCP reader is configured. Validate hints with synthetic regressions before recommending changes. Distinguish sampled process metrics from exact measurements. Never claim a billing reduction from token estimates alone.

