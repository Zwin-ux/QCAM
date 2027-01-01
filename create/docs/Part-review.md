# Review a part on GitHub

1. Export a part as `.qpart` from Create, Discord or a chat client. Commit only files that belong in the repository.
2. Save an edit at the same path and open a pull request.
3. Open **Create part review** in Actions. The job summary lists changes in millimetres and nominal volume. Bolt counts have no units.

For example, increasing the slot in P08 from 62 to 66 mm at the original width of 15 mm removes 480 mm³. This is a calculation from the dimensions. It cannot establish fit or machining safety.

The check compares the base commit with GitHub’s proposed merge. It reads Git blobs, ignores unsaved edits, and treats a rename as a removal and an addition. Invalid new parts fail the check. The limits are 8 KiB per part and 100 changed parts per run. The reviewer on the base branch takes effect after its first merge.

## Run it in another repository

Use a reviewed, full Create commit SHA that includes [the action](../../action.yml). Add this workflow under `.github/workflows/` and replace `REVIEWED_COMMIT_SHA`.

```yaml
name: Review parts
on: pull_request
permissions:
  contents: read
jobs:
  parts:
    runs-on: ubuntu-24.04
    timeout-minutes: 4
    steps:
      - uses: Zwin-ux/QCAM@REVIEWED_COMMIT_SHA
```

The action needs no account or additional secrets. People who can view the workflow summary can see the part names and dimensions. Nothing goes to a Create server.

## Compare two commits locally

From a Create checkout with Python 3 and Git, pass two full commit IDs from the same repository.

```sh
python3 -IB create/tools/part_review.py --repo /path/to/repo BASE_SHA HEAD_SHA
```

Add `--json` to include both editable parts, hashes of the normalized dimensions and the volume change. Keep that output as private as the source files.
