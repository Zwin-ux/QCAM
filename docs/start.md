# Start a job

QCAM opens on Home with no document loaded. Choose **New**, **Open…**, a recent file, or an example. Choose **Sensor plate → Project → Holder contact** for an offline example that starts at the first collision. Click the three-flute cutter in the toolbar to return Home. **Resume** reopens the active view. Returning Home pauses replay and disconnects the agent session.

![QCAM Home on Mac](start.png)

## Review a STEP file

With the [local reader](open-files.md#local-setup) installed, drop a single-solid STEP file on Home. Project opens with your part. **Part properties** shows the original unit, XYZ extents in the file orientation, volume, face count and recognized feature count. **Copy details** includes the filename and SHA-256 of the imported STEP bytes. It omits the parent folder. Reopen the file to inspect changes on disk.

Use **Drawing** to measure projected feature spacing and **Features & faces** for surface inspection. **Tool coverage** is optional. Built-in tools are fictional. Choose **Open library…** to use your own export. The saved HTML review includes the imported file fingerprint and volume. A byte fingerprint cannot establish geometric equivalence or engineering revision. Treat the filename, measurements and fingerprint as project information when sharing.

## Create a plate

1. Choose **New**. Enter the length, width and thickness of a blank plate in millimetres. Drag to orbit.
2. Choose **Slotted plate** to add a centered slot. Length includes the two round ends. The preview updates as you type. Dimensions must be between 0.1 and 2,000 mm. Leave at least 0.1 mm of material at the sides and floor. The length must exceed the width by at least 0.1 mm.
3. Choose **Save STEP and open…** and use a fresh .step or .stp filename. The [local reader](open-files.md#local-setup) generates the solid, reads the exported STEP back in memory and checks volume and slot recognition before writing. Existing files are never overwritten. The preview runs without the reader.

These are two plate templates. There is no sketch editor, arbitrary feature history or machining approval. Opening another part replaces the active document. A STEP file contains the solid, without the QCAM setup or replay. Save a review before switching parts.

## Open and return

Drop one [supported file](open-files.md) on Home or use **Open…**. Reference files can open on their own. A failed read from Home keeps the previous part available. The three example thumbnails open bundled studies. Choose **Sensor plate** for the [offline suite](suite.md).

Home stores up to ten paths and their pin state on this computer in QCAM's user data folder. It reads a recent file only when you choose it. Pinned entries stay first. A missing file can be removed or reopened at its new location. **Clear recent** removes saved paths and pins and clears the Project list. Files on disk stay untouched. The Project panel shows up to three files from this session.

| Action | Mac | Windows |
| --- | --- | --- |
| New from Home or the part view | ⌘ N | Ctrl N |
| Open from Home or the part view | ⌘ O | Ctrl O |
| Home from the part view | ⇧ ⌘ H | Ctrl Shift H |
| Save from New | ⌘ S | Ctrl S |
| Back or cancel an open request | Esc | Esc |

## Design references

[AutoCAD Start](https://help.autodesk.com/cloudhelp/2026/ENU/AutoCAD-Core/files/GUID-53EC6386-50E6-4983-A2BE-33BFB46F495B.htm) and [Inventor Home](https://help.autodesk.com/cloudhelp/2023/ENU/Inventor-Help/files/GUID-4DFDDCD8-FF43-4B90-8EF6-82E8A76ED6BC.htm) informed the New and Open choices. [Fusion Home](https://help.autodesk.com/view/fusion360/ENU/index.html?guid=GS-HOME-TAB) separates samples from work. [SOLIDWORKS Recent](https://help.solidworks.com/2025/english/solidworks/sldworks/c_recent_tab.htm) informed pinning and removing files. QCAM uses a single local document and keeps its examples optional.
