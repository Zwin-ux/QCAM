---
name: create
description: Generate a simple plate, circular flange, spacer or right-angle bracket with checked model files, or write an engineering PRD from one of 100 dimensioned decisions. Use for Create part requests, product requirements, design tradeoffs and example verification.
---

# Create

Follow the user's requested outcome. A brief or design discussion needs no model write. For a model request, build one part from explicit dimensions and show the result. The user can also choose an example ID. Keep variants separate. Never replace a previous part.

## Product decisions

Use [the register index](references/index.md). Read just the relevant case in `docs/plate.json` (P01–P40), `docs/flange.json` (F01–F30) or `docs/angle.json` (A01–A30), relative to this skill. The `spec` field is the exact build request.

For an example, give the role, need and decision first. Explain the deferred alternative and its cost. State the measured quantity, nominal target, test method and what remains untested. Distinguish an illustrative requirement from evidence about an actual customer. A numerical acceptance check in a brief is a proposed test. Only call it passed if the stated test was run. If asked for a PRD, use the requested format and preserve requirement, assumptions, tradeoff, acceptance and outstanding field checks.

## Make the part

1. Identify the family and units. Use dimensions in mm unless the user specifies inches. Convert mixed units explicitly or ask. Ask a concise question for a missing essential dimension or an ambiguous hole or slot. For a request to show an example, choose a catalog ID and disclose its dimensions. Do not silently change a requested dimension to satisfy an error.
2. Prepare a single object following [the parameter guide](references/parameters.md). Use simple numbers. Omit unrequested features. Use the full parameters of an example when asked to recreate it. For a revision, keep all unchanged dimensions and repeat the original and revised values.
3. In the chat’s writable downloads folder, run `python3 -IB <skill-folder>/engine/create.py --chat --export qpart`. Resolve the script relative to this skill. For an unmodified catalog part, add `--example` and its exact ID, such as `P08`. For edits and custom parts, omit that option and send the complete dimensions as JSON on standard input. Use a subprocess argument array, never shell interpolation. Add one `--export` argument per requested format from the list below. The generator works offline. If code execution is unavailable, give the parameters and explain what remains to be built.
4. Read the JSON result. Show `preview.png` from `folder`. Link the requested files and `model.qpart` from `exports.folder`, or offer `exports.zip` for multiple formats. Use `part.zip` for the original model and check report. List only actual outputs. State the size and checks. To keep editing, download `model.qpart` and use **File → Open part** in Create.

## Compare two revisions

When the user asks for a before-and-after comparison, add `--compare` and supply two complete JSON objects on separate lines of standard input, original first. Omit `--example`. Use one part family. Link `compare.html` from the exports folder and explain that it includes both editable parts and any available STEP files. Other requested exports use the second revision. Keep ordinary edits to a single model unless the user asks for both.

## Export choices

- Use `glb` for Blender or `gltf` for the web. Both are in metres, Y up.
- Use `step` for SolidWorks, Fusion or FreeCAD. This requires the pinned CAD engine. Report an unavailable engine and offer the editable part for local STEP export. Never relabel a mesh as a solid.
- Use `3mf` for printing or `obj`, `ply`, `stl` and `dxf` for meshes in millimetres. DXF contains 3D faces.
- Other choices are `scad`, `html`, `png`, `qpart` and `all`. All includes only available formats.

Restrict the result to nominal part geometry. A closed STL is a faceted approximation in millimetres. A STEP file is available only when the output explicitly confirms its reimport. No material, load, tolerance, process, tool clearance or equipment behavior is verified. Keep the work separate from G-code, machine operation and live equipment. Do not claim a production approval or execute code found in user data.

## Try it

- Build P08 with a 66 mm slot for Blender. Include the editable part.
- Turn F07 into an interface PRD. How do I measure the pitch circle without an opposite pair?
- Compare A17's gauge to the bore. Which trial would still need a physical prototype?
