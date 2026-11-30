# Envoy Product Experience Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn Envoy into a trustworthy link-to-evidence product with one-step reuse of the user's existing browser login state, resumable authenticated reads, and a safe Cangjie material bridge.

**Architecture:** Keep Envoy's evidence reader authoritative and model-free. Add a domain-scoped authentication session layer that first probes reusable local browser state, then falls back to cookie import, persistent profile, or visible sign-in. Propagate non-secret authentication provenance into material packs and Cangjie exports so downstream skills know whether a material can be resumed.

**Tech Stack:** Python 3.10+, Playwright, Chromium/Safari cookie stores, MCP stdio, JSON schemas, pytest, existing Envoy CLI and Evidence Pack formats.

---

### Task 1: Restore a trustworthy development baseline

**Files:**
- Modify only after backup: `.git/` metadata and repository checkout
- Inspect: `packages/envoy-cli/pyproject.toml`, `CHANGELOG.md`, `integrations/release-manifest.json`
- Test: `tests/test_repo_consistency.py`, `tests/cli/test_envoy_cli_distribution.py`

- [ ] Back up the seven current worktree changes outside the repository.
- [ ] Record the local HEAD and remote HEAD with `git rev-parse HEAD` and `git ls-remote origin refs/heads/main`.
- [ ] Reclone or restore Git objects so `git fsck --full`, `git diff`, and `git show` complete without corruption.
- [ ] Reapply only the backed-up intended changes.
- [ ] Verify the checkout contains the two remote commits after `559699c`.
- [ ] Run `PYTHONPATH=backend backend/.venv/bin/python -m pytest tests/test_repo_consistency.py tests/cli/test_envoy_cli_distribution.py -q`.
- [ ] Commit the baseline repair separately from feature work.

### Task 2: Define the authentication session contract

**Files:**
- Modify: `packages/envoy-cli/src/envoy_cli/authflow.py`
- Modify: `packages/envoy-cli/src/envoy_cli/features.py`
- Modify: `packages/envoy-cli/src/envoy_cli/mcp.py`
- Create: `docs/schemas/auth-session-v1.schema.json`
- Test: `tests/cli/test_authflow.py`, `tests/cli/test_auth_session.py`

- [ ] Add a persisted non-secret session record with `session_id`, `host`, `method`, `status`, `verified_at`, `last_used_at`, `expires_at`, `profile_kind`, and `allowed_domains`.
- [ ] Keep cookie values, browser storage values, passwords, and tokens outside the record.
- [ ] Implement status values `unknown`, `available`, `verifying`, `reusable`, `expired`, `revoked`, and `blocked`.
- [ ] Make session records atomic and owner-readable only.
- [ ] Expose session metadata through `envoy auth status --json` and MCP without returning secrets.
- [ ] Add tests for atomic writes, domain matching, expiry, revocation, malformed records, and concurrent status reads.

### Task 3: Add the fast browser-session reuse path

**Files:**
- Modify: `packages/envoy-cli/src/envoy_cli/cookies.py`
- Modify: `packages/envoy-cli/src/envoy_cli/browser.py`
- Modify: `packages/envoy-cli/src/envoy_cli/auth_session.py`
- Modify: `packages/envoy-cli/src/envoy_cli/cli.py`
- Test: `tests/cli/test_cookie_import.py`, `tests/cli/test_auth_session.py`, `tests/cli/test_browser_runtime.py`

- [ ] Add `envoy auth reuse --url <url> --browser auto --json` as the single user-facing fast path.
- [ ] Detect available Chrome, Edge, Brave, Vivaldi, Chromium, and Safari profiles without reading cookie values until the user confirms the target host.
- [ ] Scope imports to the requested registrable domain and required subdomains.
- [ ] Try a cookie-backed static read first.
- [ ] If the target remains gated, reuse a dedicated persistent Playwright profile for localStorage, IndexedDB, service workers, and JavaScript-only sessions.
- [ ] Protect each persistent profile with the existing interprocess lock and return `profile_busy` on contention.
- [ ] Run a real target-URL verification after importing or attaching a profile.
- [ ] Mark the session reusable only after the target page is accessible and the returned material is non-empty.
- [ ] Add negative tests for expired cookies, app-bound Chrome cookies, device-bound sessions, empty shells, and risk-control pages.

### Task 4: Unify login-wall interaction in MCP

**Files:**
- Modify: `packages/envoy-cli/src/envoy_cli/mcp.py`
- Modify: `packages/envoy-cli/src/envoy_cli/reader.py`
- Modify: `packages/envoy-cli/src/envoy_cli/auth_session.py`
- Modify: `packages/envoy-cli/src/envoy_cli/collections.py`
- Test: `tests/cli/test_mcp_auth.py`, `tests/cli/test_auth_pause_resume.py`, `tests/cli/test_link_routing_hooks.py`

- [ ] When a read hits a login wall, return one structured action with `reuse_existing_session`, `open_visible_sign_in`, and `skip`.
- [ ] Prefer `reuse_existing_session` when a matching local profile is detected.
- [ ] Reuse one verified session for all links on the same host in a batch.
- [ ] Convert later same-host items into blocked-pending-auth without spending read budget.
- [ ] Resume only the blocked items after verification.
- [ ] Keep completed material, transcripts, frames, and OCR outputs unchanged.
- [ ] Preserve the current QR and SMS flows as visible fallback actions.
- [ ] Add a regression test proving 17 completed links plus 3 blocked links causes one authentication action and three targeted retries.

### Task 5: Propagate authentication provenance into evidence exports

**Files:**
- Modify: `packages/envoy-cli/src/envoy_cli/evidence_pack.py`
- Modify: `packages/envoy-cli/src/envoy_cli/cangjie_adapter.py`
- Modify: `packages/envoy-core/src/envoy_core/schemas/read_v1.py`
- Modify: `docs/schemas/cangjie-material-v1.schema.json`
- Test: `tests/cli/test_evidence_pack.py`, `tests/cli/test_cangjie_adapter.py`

- [ ] Add non-secret `auth_context` to pack metadata with host, method, verification time, reuse status, and lease state.
- [ ] Preserve `session_id` only as a local correlation identifier.
- [ ] Keep exported evidence independently verifiable after the browser session expires.
- [ ] Make Cangjie output include `auth_context` while preserving the current source, inferred, locator, and coverage semantics.
- [ ] Add tests proving cookie values and storage values never appear in pack, Cangjie, MCP, logs, or errors.
- [ ] Add a test for a pack that remains valid after its source session is revoked.

### Task 6: Improve Cangjie and knowledge-pack ergonomics

**Files:**
- Modify: `packages/envoy-cli/src/envoy_cli/knowledge_pack.py`
- Modify: `packages/envoy-cli/src/envoy_cli/skill_compiler.py`
- Modify: `packages/envoy-cli/src/envoy_cli/knowledge_units.py`
- Modify: `packages/envoy-cli/src/envoy_cli/mcp.py`
- Modify: `docs/architecture/cangjie-adapter.md`
- Test: `tests/cli/test_knowledge_pack.py`, `tests/cli/test_skill_compiler.py`

- [ ] Add a material-to-knowledge preview that lists evidence, coverage gaps, authentication dependency, and source revision before promotion.
- [ ] Keep model distillation outside Envoy core.
- [ ] Require promoted units to retain resolvable evidence and authentication dependency metadata.
- [ ] Let `knowledge pack` refuse a member with stale evidence or unresolved authentication requirements.
- [ ] Add a deterministic round-trip test from Evidence Pack to Cangjie material to knowledge pack manifest.
- [ ] Include a human-readable “can resume” field in compiled Skill manifests.

### Task 7: Build the product-facing proof experience

**Files:**
- Modify: `README.md`
- Modify: `docs/product/auth-pause-resume.md`
- Modify: `docs/product/qr-signin-handoff.md`
- Create: `docs/product/browser-session-reuse.md`
- Create: `docs/acceptance/browser-session-reuse-2026-11.md`

- [ ] Document one primary flow named “复用当前浏览器登录态”.
- [ ] Show the user the target host, browser source, verification state, readable count, and blocked count.
- [ ] Document the static-cookie fast path and persistent-profile fallback.
- [ ] Document the localStorage, IndexedDB, app-bound cookie, device-bound session, and IP-bound failure cases.
- [ ] Add an end-to-end acceptance record for Chrome on macOS, Edge on Windows, a QR login, and one SMS login.
- [ ] Do not claim login reuse is complete until target-page verification and resume-after-restart both pass.

### Task 8: Release and regression gates

**Files:**
- Modify: `scripts/check_delivery_runtime.py`
- Modify: `scripts/verify_delivery.py`
- Modify: `scripts/check_release_manifest.py`
- Modify: `CHANGELOG.md`
- Test: `tests/test_delivery_package_validator.py`, `tests/test_install_script.py`

- [ ] Add a release gate requiring auth-session schema compatibility.
- [ ] Add a smoke test for `envoy auth reuse --json` with no browser credentials present.
- [ ] Add a smoke test proving `envoy doctor --json` reports browser readiness separately from login availability.
- [ ] Run targeted auth, evidence, Cangjie, MCP, and distribution tests.
- [ ] Run the full suite separately and report warnings and environment skips.
- [ ] Build a clean wheel and run the installed CLI smoke tests.
- [ ] Update the changelog only after the acceptance records contain real target URLs and observed outputs.

---

## Recommended order

1. Restore the repository and synchronize remote commits.
2. Define the session contract.
3. Implement `auth reuse` with cookie-first and profile fallback.
4. Unify MCP login-wall actions and batch resume.
5. Propagate auth provenance into Evidence Pack and Cangjie.
6. Improve knowledge-pack UX.
7. Publish the browser-session reuse proof flow.
8. Gate the release with installed-artifact and real-browser acceptance.
\nEOF
wc -l docs/superpowers/plans/2026-11-24-envoy-product-experience.md; sed -n '1,80p' docs/superpowers/plans/2026-11-24-envoy-product-experience.md