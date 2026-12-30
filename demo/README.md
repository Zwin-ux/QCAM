# Offline demo

From the repository root, run `python3 demo/build.py`. Open `demo/index.html` in a browser. Change the slot from 36 to 44 mm, inspect the plate or download the revised design. The build uses only Python’s standard library and files in this repository.

- [`parts/`](parts/) — designs, STEP files, model bundles and comparisons
- [`films/`](films/) — two captioned walkthroughs
- [`build.py`](build.py) — checks all 35 sample files and builds the self-contained player
- [`OfflineCheck.cjs`](OfflineCheck.cjs) — run `node demo/OfflineCheck.cjs demo check.html` and open the new page to exercise the player

After building, run `python3 demo/build.py --check` to compare the player with its sources. Keep generated HTML out of pull requests.
