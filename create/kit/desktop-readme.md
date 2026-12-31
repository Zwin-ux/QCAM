# Create

Ask **Build P08 for Blender and SolidWorks**. For a ZIP of all available formats, call `qcam_prompt` with `{"prompt":"Build P08","edit":"Set slot_length=66 units=mm","exports":["all"]}`. Local MCP clients with prompt support can also start from the `create_part` template.

Create a plate, flange or L-bracket from stated dimensions. Ask for **P08** to make a slotted plate. Ask for **F07** to see how an engineer could verify a five-hole interface. Search the 100 example decisions before building if you want a starting point.

## What changes on your computer

To compare an edit, use `qcam_prompt` with `prompt`, `edit` and `compare: true`. Open `compare.html` in the exports folder. It contains both editable parts and available STEP files.

The three local tools run Python 3.9+ on your machine. `qcam_prd` reads the bundled example register. `qcam_create` and `qcam_prompt` each write a new private folder under **QCAM Models** in your home directory on each request. The model path is chosen locally. The tools accept supported part descriptions, dimensions and export names. Optional exports go in a separate new folder. GLB and glTF are in metres. STEP is a solid without the native feature history. Import STL, OBJ and PLY at one millimetre per unit. It has no network client, account integration, shell, machine communication or overwrite action. As with any assistant, content that the chat client receives may be processed by that service. Use a public example first.

Open **model.html** in a browser to orbit the geometry. Press 1–4 over the focused model for Iso, XY, XZ and YZ, Home to fit, E for edges. Share **part.zip** for the model, dimensional recipe, editable OpenSCAD, preview and readback report. Set STL units to mm in the receiving application.

A local Open CASCADE environment at `~/.qcam/ocp-7.7.2` on macOS enables STEP. Other Python environments can supply `cadquery-ocp==7.7.2`. STEP is offered only after it reopens as one valid solid. Without this optional package, use the STL and editable source. No automatic dependency installation. No machining or production sign-off.

Use the client’s plugin settings to disable or remove the integration. Uninstalling a plugin leaves your own models in place. The generator source is MIT licensed. Keep the accompanying license when redistributing. Open CASCADE and the host client are separate installations with their own terms.
