# Contributing to peers-bridge

Thanks for taking the time to contribute. This project is dual-licensed
(**AGPL-3.0** for the open-source community, with a **separate commercial license**
described in [LICENSE-COMMERCIAL.md](./LICENSE-COMMERCIAL.md)), so contributions need
a Contributor License Agreement before they can be merged.

## Before you start

- **Open an issue first** for anything larger than a typo or a one-line fix. It saves
  you from building something that does not fit the project's direction.
- **Search existing issues and pull requests** so you are not duplicating work.
- **Security issues** do not go in the public tracker. Email
  [inflo@insightflo.si](mailto:inflo@insightflo.si) instead.

## Contributor License Agreement (required)

Read [CLA.md](./CLA.md). Then post this exact line as a **comment on your first pull
request** after opening it:

```text
I have read the CLA Document and I hereby sign the CLA.
```

The automated `CLA / signature` status check verifies the PR comment and records the
signature by GitHub numeric user ID on the `cla-signatures` branch. Your signature
applies to that contribution and subsequent contributions to this project. A pull
request cannot be merged until `CLA / signature` is green. The CLA keeps copyright
with you while granting InsightFlo the right to distribute your work under AGPL-3.0
**and** under a commercial license — without it, the dual-license model described in
[LICENSE-COMMERCIAL.md](./LICENSE-COMMERCIAL.md) would not be possible.

Corporate or entity contributors should email [inflo@insightflo.si](mailto:inflo@insightflo.si)
with `[CCLA]` in the subject before merging. Maintainer note: protect the
`cla-signatures` branch against deletion and force-push so the audit ledger remains
append-only.

## Workflow

1. Fork the repository and create a topic branch (`feat/…`, `fix/…`, `docs/…`).
2. Make your change; keep commits focused and messages in the existing style.
3. Add or update tests for behavior changes.
4. Run the test suite and confirm it is green before opening the pull request:

   ```bash
   python3 -m pytest tests/ -q
   ```

   The tests import the repository as the `peers_bridge` package, so run them from a
   directory where that name resolves — for example a parent folder containing a
   `peers_bridge` symlink to the checkout.

5. Open the pull request against `main` and describe what changed and why.

## What reviewers look for

- **Behavior is tested.** New endpoints, adapters, and bridge paths need a test.
- **No secrets in the diff.** Tokens, hub URLs, email addresses, and personal hostnames
  stay in environment files, never in source.
- **Licensing is respected.** Third-party code must be compatible with AGPL-3.0 and
  recorded in [THIRD_PARTY_LICENSES.md](./THIRD_PARTY_LICENSES.md) with its original
  notice.
- **The runtime adapters keep working.** Changes to shared code paths are expected to
  keep the OpenBot, Hermes, and Claude Code bridges functional.

## Bringing in outside code

Use the first way that fits:

1. **Package** (the default): a library with released versions. Commit its lock file
   (`Cargo.lock`, `go.sum`, `pubspec.lock`) and build from it, for example with
   `cargo build --locked`. Update versions on purpose, with `cargo update -p <crate>`,
   not as a side effect of another change.
2. **Sync**: configuration, templates, or documents whose original lives elsewhere. Copies
   go one way, so change the original and never the copy.
3. **Subtree**: code we must change here while still taking upstream updates. Use
   `git subtree add` and `git subtree pull` with `--squash`.
4. **Submodule**: only when the outside repository has to stay separate and is changed
   together with this one. It adds a step to every clone and image build.

When you copy, adapt, or closely follow outside code, add it to
[THIRD_PARTY_LICENSES.md](./THIRD_PARTY_LICENSES.md) in the same pull request: source URL,
the full upstream commit you worked from, affected files, and the original license notice.
If the commit is not known, write "not recorded" instead of guessing.

## Style

- Python: standard library only for `peers_client.py` and the bridge scripts, no new
  runtime dependencies.
- TypeScript: `broker.remote-hub.ts` runs standalone on Bun with no build step.
- **Documentation**: keep bilingual parity between `README.md` and `README.ko.md`, and keep version examples synchronized with `VERSION`.

### Bilingual Documentation Parity (`README.md` ↔ `README.ko.md` + `VERSION` sync)

When changing user-facing CLI flags, installation flows, bot integrations, security rules, or versioned examples:

1. Update **both** `README.md` (English) and `README.ko.md` (Korean) in the same PR so neither manual drifts behind.
2. Keep every version example (such as `/health` JSON output) aligned with the root `VERSION` file and verified against `GET /api/version`.
3. Update `docs/README.md` and `llms.txt` whenever adding, renaming, or retiring documentation playbooks.
