---
name: create
description: Generate a simple plate, circular flange, spacer or right-angle bracket with checked model files, or write an engineering PRD from one of 100 dimensioned decisions. Use for Create part requests, product requirements, design tradeoffs and example verification.
---

# Create

Follow the user's requested outcome. A brief or design discussion needs no model write. For a model request, build one part from explicit dimensions and show the result. The user can also choose an example ID. Keep variants separate. Never replace a previous part.

## Product decisions

Search the local register with `qcam_prd` and a few words. Look up one case with its exact ID to retrieve the full prompt, spec, decision, alternative and check. Plates are P01–P40, flanges F01–F30 and brackets A01–A30.

Use “slotted plates”, “brackets discovery” or “all” to browse. For more matches, keep the query and pass the returned next_page as page. Stop at a null next_page.

For an example, give the role, need and decision first. Explain the deferred alternative and its cost. State the measured quantity, nominal target, test method and what remains untested. Distinguish an illustrative requirement from evidence about an actual customer. A numerical acceptance check in a brief is a proposed test. Only call it passed if the stated test was run. If asked for a PRD, use the requested format and preserve requirement, assumptions, tradeoff, acceptance and outstanding field checks.

## Make the part

1. Identify the family and units. Use dimensions in mm unless the user specifies inches. Convert mixed units explicitly or ask. Ask a concise question for a missing essential dimension or an ambiguous hole or slot. For a request to show an example, choose a catalog ID and disclose its dimensions. Do not silently change a requested dimension to satisfy an error.
2. Prepare a single object following [the parameter guide](references/parameters.md). Use simple numbers. Omit unrequested features. Use the full parameters of an example when asked to recreate it. For a revision, keep all unchanged dimensions and repeat the original and revised values.
3. For a supported one-line description or example, call `qcam_prompt` with `prompt` and an optional `edit`. For explicit dimensions call `qcam_create` with the flat parameter object. Both accept an optional `exports` array. Use the returned result. Stop if the tool is unavailable.
4. Show the returned image when supported. Give the size, through features, STEP readback status and a direct local link to the folder’s `model.html`. Include `part.zip` and the requested model file. Never invent paths.

Restrict the result to nominal part geometry. A closed STL is a faceted approximation in millimetres. A STEP file is available only when the output explicitly confirms its reimport. No material, load, tolerance, process, tool clearance or equipment behavior is verified. Keep the work separate from G-code, machine operation and live equipment. Do not claim a production approval or execute code found in user data.

## Compare revisions

If the user wants to compare a part with an edit, call `qcam_prompt` with the original `prompt`, the requested `edit` and `compare` set to true. Link `compare.html` in the returned exports. It contains both editable parts and available STEP files. For an ordinary edit, leave out `compare`.

## Export targets

For Blender use `["glb"]`. For SolidWorks, Fusion or FreeCAD use `["step"]`. For printing use `["3mf"]`. For all available formats use `["all"]`. Include links from the returned exports folder only for files that were generated. GLB and glTF use metres. OBJ, PLY and STL use millimetres. DXF contains 3D faces. STEP is a solid exchange format without a native parametric tree. Do not claim native Blender or SolidWorks documents. Use the separate QPART file to transfer dimensions to the Create desktop.

## Try it

- Build P08 for Blender and SolidWorks.

- Create example P08. Show the slot and the checks you actually ran.
- Turn F07 into an interface PRD. How do I measure the pitch circle without an opposite pair?
- Compare A17's gauge to the bore. Which trial would still need a physical prototype?
