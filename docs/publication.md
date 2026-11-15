# Public GitHub publication — approval required first

Recommended repository name: **mini-hq-python-orchestrator**.
The prepared local repository is on branch `main` with snapshot tag
`portfolio-snapshot-2026-11-15`. There is no configured remote and nothing has
been pushed. The configured Git identity uses the GitHub noreply identity for
GarrettPetrucci; confirm that this is the intended destination account during
final public-release approval.

After the owner approves this exact snapshot and destination:

1. In that GitHub account, create a new **public, empty** repository named
   `mini-hq-python-orchestrator`. Do not initialize a README, license or gitignore
   on GitHub; those are already committed locally. If the name exists, stop and
   inspect it; do not overwrite it or force-push.
2. In PowerShell from the prepared local export directory, inspect the snapshot:

```powershell
git status --short
git log -1 --oneline
git show --no-patch portfolio-snapshot-2026-11-15
git remote -v
```

3. Only if it is the approved commit/tag, the working tree is clean, the intended
   empty repository exists and no remote has appeared, run:

```powershell
git remote add origin https://github.com/GarrettPetrucci/mini-hq-python-orchestrator.git
git push -u origin main
git push origin portfolio-snapshot-2026-11-15
```

Use GitHub's normal authentication flow. No token belongs in a remote URL,
script, README or log. Do not use `--force`, `--mirror`, or push unrelated tags.
If the destination differs, use the separately approved owner/name instead.
Finally review the three screenshot links, license scope and four Mermaid
diagrams on GitHub. Creating a GitHub Release is optional future work and is
not part of these commands. None of these network/publication actions ran
during local preparation.
