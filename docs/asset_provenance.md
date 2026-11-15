# Asset provenance and image distribution

## Owner attestation — November 15, 2026

The owner states that all Mini HQ artwork—office backgrounds, desks, avatars
and other images—was AI-generated, with no external artwork downloaded or
intentionally incorporated. The owner also states that application logic
originated from their ideas and requirements using ChatGPT and Codex, with no
code intentionally copied from external projects. These statements are
recorded as owner attestations, not independently proven origin facts.

This new evidence supersedes the earlier freeze's unresolved-provenance
withholding decision. The earlier audit did not establish an external website
source. The current inspection found no concrete external artwork file,
downloaded asset attribution or dependency distribution issue requiring the
selected images to be excluded.

## Included minimum active set

Thirty original asset files are included: the active room, six desks, three
cushions, laptop, sixteen directional idle/walk frames, one emote sheet, and
two animation/emote manifests. Each is loaded by the existing renderer or its
active manifests. All copied bytes match their actual original paths and
SHA-256 values in the [asset manifest](../evidence/asset_manifest.json).
The other 397 asset files—retired artwork, source/reference sheets, drafts,
previews and archives—remain in the original project. Optional unused
`template`/`directional_reference` keys are omitted from the safe app example
to avoid referencing deliberately excluded redundant source sheets. Original
configuration is unchanged.

All three genuine screenshots are included unchanged:

| File | Dimensions / format | What it actually shows |
| --- | --- | --- |
| office_view.png | 2552×1389 PNG | Office scene, six stations, one avatar, TV and board; captured Week 10 label and issue count |
| operations_board.png | 2539×1353 PNG | Historical Week 8 operation controls/status/durations, including failure and disabled/automatic-off entries |
| activity_center.png | 2546×1384 PNG | Successful and failed real run history, with no active operation visible at capture |

[Screenshot hashes](../evidence/screenshot_metadata.json) identify the original
files in `github_screenshots`; captions make no fresh execution claim. All 31
included PNGs (28 assets and three screenshots) were decoded, visually reviewed,
and inspected for sensitive metadata/embedded payloads. Metadata contains only
color/DPI keys, no EXIF entries, and no bytes follow PNG IEND. No visible
credentials, private paths or account/network data required redaction. The
[image inspection inventory](../evidence/image_review.json) records the checks.
A schedule editor, raw log view and authenticated receipt screenshot were not
supplied; none was manufactured.

## Provider terms and copyright are different questions

OpenAI is identified for coding assistance by the owner's attestation. Its
[individual Terms of Use](https://openai.com/policies/terms-of-use/) and
[Services Agreement, section 4](https://openai.com/policies/services-agreement/)
assign OpenAI's output rights, if any, to the user/customer as between the
parties, subject to law and their terms. They also retain user responsibility
for inputs/use and warn that outputs can be similar. This supports distributing
the user's eligible outputs; it does not establish a unique copyright or clear
third-party rights automatically. Terms were reviewed November 15, 2026;
individual asset generation dates, account plans and provider logs were not
independently established. No image file identifies its exact generation
provider/model, so OpenAI terms are not presented as a proven license chain for
every PNG. No unsupported provider guess or additional service is invented.

The [U.S. Copyright Office's January 29, 2025 report announcement](https://newsroom.loc.gov/news/copyright-office-releases-part-2-of-artificial-intelligence-%20report/s/f3959c36-d616-498d-b8f9-67641fd18bab)
distinguishes sufficient human expressive contributions from merely supplying
prompts. AI assistance does not itself prevent protection of qualifying human
contributions. This review therefore declares neither automatic copyright
protection nor automatic public-domain status for the images or code.

## License boundary and acceptance limit

MIT covers the original software as explained in [license scope](../LICENSE_SCOPE.md).
Images are included for the owner's portfolio presentation; no separate general
image-reuse license has been chosen. This is not a restriction on rights already
available under law. Exact provider provenance and legal copyright status remain
qualified evidence limits, not findings of a concrete distribution violation.

Restored assets allow isolated loading/rendering of the room, props, avatar and
emotes without FFP. That focused check is not full native GUI/host or FFP
acceptance; the repository remains a source portfolio snapshot with external
backend/environment requirements. No original artwork was changed or regenerated.
