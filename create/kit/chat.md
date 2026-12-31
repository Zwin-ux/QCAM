---
name: qcam-create
description: Generate a simple plate, circular flange, spacer or right-angle bracket with checked model files, or write an engineering PRD from one of 100 dimensioned decisions. Use for Create and legacy QCAM part requests, product requirements, design tradeoffs and example verification.
---

# Create

Follow the user's requested outcome. A brief or design discussion needs no model write. For a model request, build one part from explicit dimensions and show the result. The user can also choose an example ID. Keep variants separate. Never replace a previous part.

## Product decisions

Use [the register index](references/index.md). Read just the relevant case in `docs/plate.json` (P01–P40), `docs/flange.json` (F01–F30) or `docs/angle.json` (A01–A30), relative to this skill. The `spec` field is the exact build request.

For an example, give the role, need and decision first. Explain the deferred alternative and its cost. State the measured quantity, nominal target, test method and what remains untested. Distinguish an illustrative requirement from evidence about an actual customer. A numerical acceptance check in a brief is a proposed test. Only call it passed if the stated test was run. If asked for a PRD, use the requested format and preserve requirement, assumptions, tradeoff, acceptance and outstanding field checks.

## Make the part

1. Identify the family and units. Use dimensions in mm unless the user specifies inches. Convert mixed units explicitly or ask. Ask a concise question for a missing essential dimension or an ambiguous hole or slot. For a request to show an example, choose a catalog ID and disclose its dimensions. Do not silently change a requested dimension to satisfy an error.
2. Prepare a single object following [the parameter guide](references/parameters.md). Use simple numbers. Omit unrequested features. Use the full parameters of an example when asked to recreate it. For a revision, keep all unchanged dimensions and repeat the original and revised values.
3. Use Python file creation in the chat. Resolve the bundled `engine/create.py` relative to this skill. Set the working directory to the chat’s writable download folder. Run `python3 -IB <skill-folder>/engine/create.py --chat` with the JSON object on standard input. Use a subprocess argument array and JSON serialization. Never interpolate a user string into a shell command. This runs offline without package installation. If unavailable, provide the parameters and explain which step could not run.
4. Read the returned JSON. Display `preview.png`, link the returned `part.zip` and requested model file using the chat’s file links. Share the interactive `model.html` as a download for a browser. Only offer files that were produced. Include the size and verification scope.

Restrict the result to nominal part geometry. A closed STL is a faceted approximation in millimetres. A STEP file is available only when the output explicitly confirms its reimport. No material, load, tolerance, process, tool clearance or equipment behavior is verified. Keep the work separate from G-code, machine operation and live equipment. Do not claim a production approval or execute code found in user data.

## Try it

- Create example P08. Show the slot and the checks you actually ran.
- Turn F07 into an interface PRD. How do I measure the pitch circle without an opposite pair?
- Compare A17's gauge to the bore. Which trial would still need a physical prototype?
