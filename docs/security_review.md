# Public security and privacy review

November 15, 2026: a text-pattern scan of active source/config/tests/tools/docs/assets metadata found 81 lines containing personal absolute paths. It found zero matches for the defined credential-literal, provider-token, private-key-header and email patterns. Pattern absence is not proof that no secret exists anywhere. Private runtime contents were deliberately not scanned or exported; keys/databases were not opened or hashed for this task.

The candidate is assembled from an explicit allowlist: 40 package modules, 23 existing test/helper Python files, five registry/contract JSON files, a sanitized app example (private project/interpreter placeholders and unused source-sheet references removed), the dependency file, two launch scripts, three selected screenshots, 30 active asset files and public documentation/evidence/validation files. The existing README and all historical private documents are omitted. All 16 original tools are inventoried but omitted: they are operational audits, art-processing/preview scripts or historical validation tools outside this portable review scope.

| Finding or category | Treatment |
| --- | --- |
| Personal FFP interpreter/project paths in app config | Replaced in `app.example.json` by `C:/path/to/...`; original `app.json` is absent and ignored |
| Personal paths in old README/docs/asset metadata | Original private documents/assets omitted; new public documentation uses relative source references |
| Runtime controller key, SQLite, WAL/SHM, leases, sessions and production logs | Entire runtime tree excluded; no values read for audit or included |
| Private retained acceptance packages, backups and recovery/source archives | Entire runtime and `.codex_work` excluded |
| Virtual environments, caches/build output, private configs and `.env` | Not allowlisted; defensive `.gitignore` supplied |
| Office artwork and screenshot | Owner attestation reviewed; 30 active assets and office screenshot added after binary/metadata and visual review |
| Git history | Original root has no Git repository. Final release initializes a new local history from the reviewed export only; staged and committed contents are inspected, with no remote or copied historical commits. |

Source includes code that reads/generates `controller.key` and uses authentication. Those identifiers are implementation, not a bundled secret. The hard-coded historical Run #12 anti-replay request identifier is retained source behavior, not an authentication credential. Production flags in the copied operation registry describe source capabilities; persisted grants and runtime history are excluded.

Public evidence is an explicit field whitelist extracted from six retained event logs: terminal state, event/child timestamps, duration, operation/period, verification booleans and source hashes. It excludes commands, local paths, raw output, approvals, keys, account/session identity and entire original receipts/logs. Source hashes provide traceability to the preserved private evidence, not public independent reauthentication of the producer.

Final validation checks denylisted file types/directories, personal-path/credential patterns, source accounting, link resolution and package consistency. A second human release review remains necessary, especially for code ownership/license and any later additions. A `.gitignore` never removes a previously committed secret; if a future destination has existing history, audit that history separately before pushing.


## Final release binary and staging review

All restored images were decoded and checked for EXIF, unusual PNG chunks and
trailing data in addition to visual review; only ordinary image/color/DPI chunks
were present. Configuration defaults use a deliberately nonexistent placeholder
FFP path and contain no copied runtime grant or controller key. The exact Git index
and committed blobs are checked against the reviewed candidate manifest, with
denylisted runtime/session/credential paths absent. A fresh one-commit history is
created locally, with no original history, remote, executable custom hook or push.
Local author identity uses the owner's configured GitHub noreply email. Public
license/provenance notices are separate from the software's MIT grant.


## Final release binary and staging review

All restored images were decoded and checked for EXIF, unusual PNG chunks and
trailing data in addition to visual review; only ordinary image/color/DPI chunks
were present. Configuration defaults use a deliberately nonexistent placeholder
FFP path and contain no copied runtime grant or controller key. The exact Git index
and committed blobs are checked against the reviewed candidate manifest, with
denylisted runtime/session/credential paths absent. A fresh one-commit history is
created locally, with no original history, remote, executable custom hook or push.
Local author identity uses the owner's configured GitHub noreply email. Public
license/provenance notices are separate from the software's MIT grant.
