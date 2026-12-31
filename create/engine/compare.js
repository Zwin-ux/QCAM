
(() => {
  "use strict";
  const pair = __PAIR__;
  const get = id => document.getElementById(id);
  const all = selector => document.querySelectorAll(selector);
  const label = i => "Rev " + String(pair.versions[i].revision).padStart(2, "0");
  const number = v => v.toLocaleString("en-US", {maximumFractionDigits: 9});
  const volume = v => v.toLocaleString("en-US", {maximumFractionDigits: 6}) + " mm³";
  function text(parent, tag, value, cls) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    node.textContent = value;
    parent.append(node);
    return node;
  }
  function download(parent, file, name, rev) {
    const link = text(parent, "a", name);
    link.download = file;
    link.href = "data:application/octet-stream;base64," + pair.downloads[file];
    link.setAttribute("aria-label", "Download " + label(rev) + " " + name);
    const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    icon.setAttribute("viewBox", "0 0 20 20");
    const path = document.createElementNS(icon.namespaceURI, "path");
    path.setAttribute("d", "M10 2v10m-4-4 4 4 4-4M3 12v5h14v-5");
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "1.7");
    icon.append(path);
    link.prepend(icon);
  }

  get("a").textContent = label(0);
  get("b").textContent = label(1);
  for (const change of pair.changes) {
    const item = text(get("changes"), "div", "", "change");
    text(item, "div", change.label, "note");
    const values = text(item, "p", number(change.before));
    text(values, "span", "→");
    text(values, "strong", number(change.after) + (change.unit === "mm" ? " mm" : ""));
  }
  if (!pair.changes.length) text(get("changes"), "p", "No dimension changes.");
  const delta = pair.delta;
  get("delta").textContent = (delta > 0 ? "+" : delta < 0 ? "−" : "") + volume(Math.abs(delta));
  if (delta === 0 && pair.changes.length) {
    text(get("delta").parentNode, "p", "Equal net volume can hide a change in shape.", "note");
  }
  pair.versions.forEach((version, i) => {
    const card = text(get("files"), "section", "", "version");
    const title = text(card, "h3", "");
    text(title, "span", i ? "B" : "A", i ? "tag" : "tag old");
    title.append("  " + label(i) + (i ? " · Selected" : " · Parent"));
    text(card, "p", pair.meshes[i].size + " · " + volume(version.volume_mm3), "size");
    const files = text(card, "div", "", "files");
    if (version.step) download(files, version.step, "STEP", i);
    download(files, version.part, "QPART", i);
  });
  const note = pair.versions.some(v => v.step) ? "Open STEP in Create Mill or QPART in Create." :
    "Open QPART in Create to edit the dimensions. Neither revision includes STEP.";
  get("scope").textContent = note + " Nominal geometry only. Toolpaths and clearance are unchecked.";

  const slider = get("slider");
  function reveal(position) {
    const scene = get("scene");
    slider.value = position;
    slider.setAttribute("aria-valuetext", label(0) + " " + position + "% · " + label(1) + " " + (100-position) + "%");
    scene.style.setProperty("--split", position + "%");
    scene.dataset.end = String(position === 0 || position === 100);
    for (const button of all("[data-position]")) {
      const value = Number(button.dataset.position);
      button.setAttribute("aria-pressed", String(value === 50 ? position > 0 && position < 100 : value === position));
    }
  }
  for (const button of all("[data-position]")) {
    button.onclick = () => reveal(Number(button.dataset.position));
  }
  slider.oninput = () => reveal(slider.valueAsNumber);
  // The range handles keyboard and assistive input. Only the visible seam and grip drag.
  const divider = get("divider");
  let drag = null;
  divider.onpointerdown = event => {
    if (drag || event.button !== 0) return;
    event.preventDefault();
    slider.focus({preventScroll: true});
    divider.setPointerCapture(event.pointerId);
    drag = {id: event.pointerId, x: event.clientX, split: Number(slider.value)};
  };
  divider.onpointermove = event => {
    if (drag?.id !== event.pointerId) return;
    const change = (event.clientX - drag.x) * 100 / divider.getBoundingClientRect().width;
    reveal(Math.max(0, Math.min(100, Math.round(drag.split + change))));
  };
  divider.onpointerup = divider.onpointercancel = divider.onlostpointercapture = event => {
    if (drag?.id === event.pointerId) drag = null;
  };
  reveal(50);

  try {
    const meshes = pair.meshes.map(mesh => ({
      positions: new Float32Array(mesh.points.flat()), indices: new Uint16Array(mesh.faces.flat()),
    }));
    const parent = createViewport(get("parent"));
    const camera = createViewport(get("selected"), state => {
      parent.follow(state);
      get("status").textContent = Math.round(state.zoom * 100) + "%";
      for (const button of all("[data-view]")) {
        button.setAttribute("aria-pressed", String(state.view === button.dataset.view));
      }
    });
    parent.setMesh(meshes[0], pair.kind, false, meshes[1], true);
    camera.setMesh(meshes[1], pair.kind, false, meshes[0], true);
    for (const button of all("[data-view]")) button.onclick = () => camera.view(button.dataset.view);
    get("in").onclick = () => camera.zoom(1.2);
    get("out").onclick = () => camera.zoom(1 / 1.2);
    get("fit").onclick = () => camera.fit();
    get("problem").hidden = true;
  } catch {
    get("problem").textContent = "The 3D preview is unavailable. Dimensions and downloads are still available.";
  }
})();
