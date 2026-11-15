# Validation scope and actual release results

November 15, 2026: `python -I -B tools/validate_portfolio.py` ran in a fresh
disposable copy with `config/app.json` copied from the safe example. Exit **0**;
**17 tests passed in 1.676 seconds**, zero failures, errors or skips. Seven
existing `test_weekly.PeriodTests` and ten existing `test_foundation.FoundationTest`
cases cover reporting/game-week conversion, DST/year boundaries, demo states,
failures/approvals, duplicate/concurrent admission, dependency propagation and
disposable SQLite/JSONL persistence. [Exact transcript](../evidence/offline_validation.txt).

The focused restored-asset check loaded the actual `RoomRenderer`, `Employee`,
`AnimatedSprite` and `EmoteSprite` against bundled files without FFP. Room/prop
rendering at 600×350 and 1200×700 passed, with nine animation states, sixteen
unique directional frame files and fifteen emote icons. Frames were rendered
only in memory. No new illustrative screenshot was presented as historical UI.
No Tk Application, background host, scheduler, owner IPC, football producer or
real publication was started. Full native GUI/FFP acceptance is not claimed.

The invocation parsed 64 Python files; local relative imports were consistent;
configuration loaded six workflows, sixteen execution entries and seventeen
catalog entries. It verified **104 unchanged copied source/config/launch/image
hashes**, resolved the then-current 81 Markdown links, and linted four Mermaid
blocks. Final link counts are in [static validation](../evidence/final_static_validation.json).
Mermaid checks cover type and balanced delimiters; no rendering engine or
GitHub renderer was run. The unchanged diagrams use ordinary flowchart syntax.

All 31 included PNGs were fully decoded and inspected beyond regex: signatures,
chunk types, metadata, EXIF and trailing bytes; no suspicious embedded payload
or sensitive metadata was found. Every screenshot and the asset contact sheet
were visually reviewed. [Image review](../evidence/image_review.json).
Text/config scans found zero known secret/personal-path matches in publishable
candidate files. The finite patterns are not an absolute absence proof.

The validation helper now ignores Git administration and local ignored setup/
runtime directories when reviewing publishable files, and checks the added
asset/screenshot hashes. This fixes review of an actual cloned checkout with a
local virtual environment; it does not change application behavior. The separate
release audit inspects the exact Git index and committed tree, so ignored files
cannot be smuggled into the snapshot. Local `config/app.json` remains ignored.
Socket connection/bind and subprocess execution are blocked while tests run;
SQLite and writes are restricted to disposable fixtures. No dependency download.

The earlier 17-test/1.431-second freeze result remains historical private
evidence, not this release's timing. Its initial two broken documentation links
were resolved in that earlier phase. The complete historical suite was not
rerun: older registry/room assertions remain superseded, and end-to-end FFP,
native tray/pipe ownership and production settings remain unverified.

[Export manifest](../evidence/export_manifest.json), [asset manifest](../evidence/asset_manifest.json)
and [release review](release_review.md) identify the frozen files and remaining
acceptance/rights qualifications. Commit/tag/tree receipts are retained in the
private development record to avoid self-referential commit hashes.
