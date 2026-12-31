# Create shared MCP

A small, single-process review server for the portable Create engine. It accepts a catalog ID or non-confidential dimensions. There are no accounts, secrets in the client, file uploads, remote scripts, persistent projects, machine commands or STEP dependencies.

## Try a real design change

Add the HTTPS origin followed by `/mcp` as a Streamable HTTP server with no authentication. An MCP client may ask you to approve a tool call.

1. Ask “Look up P08. How much travel does its 14 mm bushing have?”
2. Ask “Make P08 and show the interactive model here.”
3. Ask “Change only the slot length to 66 mm. Show the new model and the change in nominal volume.”

The 126 × 70 × 8 mm plate has four 4.5 mm mounting holes. The 15 mm wide slot gains 4 mm of travel. At nominal dimensions the material removed is 4 × 15 × 8 = 480 mm³. Review fit, tolerances, loads and manufacturing separately.

| Operation | Inputs | Output |
| --- | --- | --- |
| `qcam_prd` | A short query, optional page, or one of P01–P40, F01–F30 and A01–A30 | A result page or an authored brief with a decision, alternative and proposed test |
| `qcam_create` | An example ID with optional millimetre edits, or a complete plate, flange or angle in mm or in | Interactive 3D part with dimensions, file export and geometric checks |

In an MCP Apps host, drag the part to orbit, select a view, change the slot length and press Update. Switch between Original and Revised without moving the camera. Both use the same scale for the current viewing direction. The fit uses the larger projected extents of the two models and centers each on its own bounds. Use a separate inspection for alignment to a shared datum. The named views ease over 360 ms, or switch immediately with reduced motion. Choose **Save → QPART** to edit the displayed revision in [Create](../create/#desktop) with **File → Open part**. Save can also export the checked STL or a ZIP with that STL, OpenSCAD, parameters, a PNG preview and the inspection report. Saving depends on host support. Edits make a new tool call. Orbit, zoom and comparison are local.

### Local candidate · Dimension guide

Select **Show dimension guide** to align the part and read the current dimension. Change the field to follow another feature, or orbit freely and return to the indicated view. Use Fit when the endpoints are outside the viewport. The guide is a nominal reference drawn from the checked parameters at the model's projected scale. It cannot measure arbitrary uploaded geometry or manufacturing tolerances.

Try the plate in the film. Specify 100 × 60 × 8 mm, square corners, four Ø6 mm through holes at 10 mm from each adjacent edge and a centered 36 × 10 mm through slot along X. Change only the slot length to 44 mm. Before Update, the label and guide still identify 36 mm. After Update, switch between **Original** and **Revised**. The selected name and length should change together. The −640 mm³ difference compares the same pair in both views. Invalid or pending fields cannot replace the checked download.

This source builds Create 0.2.1, a follow-up to the submitted 0.2.0 version. Its new resource has a different fingerprint. Deployment and directory review are separate steps.

The MCP Apps resource is self-contained. Tool metadata advertises a content-addressed `ui://` resource. The host receives a base64 ZIP in `result._meta["qcam/part"].zip`. Before rendering, the app compares the displayed dimensions, bounds, volume and openings with the archive's parameter and report records. In secure contexts it also verifies the ZIP, parameter file and STL digests. Only the first accepted tool notification initializes the card. A later edit must answer its own tool call. A delayed host replay cannot swap out the comparison. No embedded third-party page, upload service, direct network call, external URL or persistent part record is needed. Plain clients can use the numeric results and the same metadata. Providers can retain tool results with a conversation. Send non-confidential data only.

## Run and verify

From the repository root, run `cd connector` first. Use Python 3.12.16. The only server dependency is the hash-locked Waitress WSGI server. The desktop engine files under `source` are immutable copies of the v0.1.2 portable subset. No package installation is needed for the geometry itself.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: --no-deps --require-hashes -r requirements.txt
shasum -a 256 -c source/SHA256SUMS
.venv/bin/python -IB -m unittest discover -s tests -v
uvx ruff@0.11.13 check .
uvx ruff@0.11.13 format --check .
PORT=49325 .venv/bin/python -IB app.py
```

Run the following from a separate terminal with Node 26 and Chrome installed. Use new private output directories on each run. Test clients exercise both MCP protocol generations and a real browser. No user browser profile, account, file input or remote service is required.

```sh
npm ci --prefix tests --ignore-scripts --no-audit --no-fund
umask 077
mkdir -p private
check=$(mktemp -d private/check.XXXXXX)
mkdir "$check/http" "$check/view"
node tests/http-client.cjs http://127.0.0.1:49325 "$check/http"
node tests/view.cjs http://127.0.0.1:49325 "$check/view"
node tests/mesh.cjs
node tests/dimensions.cjs "$PWD/.venv/bin/python" "$check/dimensions"
```

## Operate

- Keep deployment credentials outside the repository. Build from the connector directory using the pinned Dockerfile, one replica, one process, port 8080, and health check `/healthz`. The non-root process uses a temporary directory per model. Railway sets `RAILWAY_PUBLIC_DOMAIN`. The process binds only to loopback when this variable is absent.
- Pin each deployment to a reviewed commit. Check the health route, both protocol clients, model opening and downloads against the HTTPS origin. Roll back to the last known good commit if a check fails. Refresh the client tool definitions and start a fresh conversation after a UI change. An earlier message may refer to an older resource. No database migration is necessary.
- The optional `QCAM_OPENAI_CHALLENGE` value is the public one-line domain challenge from the portal. Do not use an API key or an account token. Omit this variable unless verifying the service.
- Limit input to 64 KiB. Admit one active generator and two waiters with a five-second wait each. Limit generation to an initial burst of 12 and four more per minute across the process. Invalid designs use general request capacity only.
- Each result is limited to 1 MiB of compressed files and a 2 MiB STL. There is no remote model storage. A service-wide response limit on large bodies allows a 16 MiB burst and refills at 2 MiB per minute. On a capacity response, keep the existing part and retry the edit after one minute.
- Keep the provider spending alert enabled. Resource and transfer limits control ordinary use and do not create a hard billing cap. Before adding replicas, centralize admission control. Scale when measured capacity refusals or timeouts indicate demand.
