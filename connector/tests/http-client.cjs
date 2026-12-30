"use strict";

// Two independent MCP clients. Only public examples, with no account or host state.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {createHash} = require("node:crypto");
const {crc32, inflateRawSync} = require("node:zlib");
const old = require("@modelcontextprotocol/sdk/client/index.js");
const legacy = require("@modelcontextprotocol/sdk/client/streamableHttp.js");
const modern = require("@modelcontextprotocol/client");

const MIME = "text/html;profile=mcp-app";
const LEGACY_VERSION = "2025-11-25";
const CURRENT_VERSION = "2026-07-28";
const SERVER_INFO = "io.modelcontextprotocol/serverInfo";
const MEMBERS = ["model.stl", "model.scad", "parameters.json", "report.json", "preview.png"];
const MAX_ZIP = 1024 * 1024;
const MAX_MEMBER = 2 * 1024 * 1024;
const hash = bytes => createHash("sha256").update(bytes).digest("hex");
const json = bytes => JSON.parse(bytes.toString("utf8"));
const orderedKeys = object => Object.keys(object).sort();

function plainResult(result) {
  assert.equal(result.isError, false, result.content?.[0]?.text?.slice(0, 160));
  assert.equal(result.content.length, 1);
  const [content] = result.content;
  assert.deepEqual(orderedKeys(content), ["text", "type"]);
  assert.equal(content.type, "text");
  assert(Buffer.byteLength(content.text) < 8192);
  assert(!/(?:https?:\/\/|blob:|data:|\/part#)/i.test(content.text), "URL in model-visible content");
  assert.deepEqual(JSON.parse(content.text), result.structuredContent);
  return result.structuredContent;
}

function unzip(archive) {
  // This service emits five small, unencrypted, non-ZIP64 deflate entries with fixed ASCII names.
  assert(archive.length >= 22 && archive.length <= MAX_ZIP);
  const end = archive.length - 22;
  const u16 = position => archive.readUInt16LE(position);
  const u32 = position => archive.readUInt32LE(position);
  assert.equal(u32(end), 0x06054b50);
  assert.equal(u16(end + 4), 0);
  assert.equal(u16(end + 6), 0);
  assert.equal(u16(end + 8), MEMBERS.length);
  assert.equal(u16(end + 10), MEMBERS.length);
  assert.equal(u16(end + 20), 0);
  const directory = u32(end + 16);
  assert.equal(directory + u32(end + 12), end);

  const files = new Map();
  let entry = directory;
  let local = 0;
  for (const name of MEMBERS) {
    assert(entry + 46 <= end && local + 30 <= directory);
    assert.equal(u32(entry), 0x02014b50);
    assert.equal(u32(local), 0x04034b50);
    assert.equal(u32(entry + 42), local);
    assert.equal(u16(entry + 8), 0);
    assert.equal(u16(local + 6), 0);
    assert.equal(u16(entry + 10), 8);
    assert.equal(u16(local + 8), 8);
    const checksum = u32(entry + 16);
    const compressed = u32(entry + 20);
    const size = u32(entry + 24);
    assert(size > 0 && size <= MAX_MEMBER && compressed > 0);
    assert.equal(u32(local + 14), checksum);
    assert.equal(u32(local + 18), compressed);
    assert.equal(u32(local + 22), size);
    const nameLength = Buffer.byteLength(name);
    assert.equal(u16(entry + 28), nameLength);
    assert.equal(u16(local + 26), nameLength);
    assert.equal(u16(entry + 30), 0);
    assert.equal(u16(entry + 32), 0);
    assert.equal(u16(local + 28), 0);
    assert.equal(archive.toString("ascii", entry + 46, entry + 46 + nameLength), name);
    assert.equal(archive.toString("ascii", local + 30, local + 30 + nameLength), name);
    const start = local + 30 + nameLength;
    local = start + compressed;
    assert(local <= directory);
    const data = inflateRawSync(archive.subarray(start, local), {maxOutputLength: size});
    assert.equal(data.length, size);
    assert.equal(crc32(data), checksum);
    files.set(name, {data, compressed});
    entry += 46 + nameLength;
  }
  assert.equal(entry, end);
  assert.equal(local, directory);
  return files;
}

function checkStl(stl, slotLength, report) {
  assert(stl.length >= 84);
  const triangles = stl.readUInt32LE(80);
  assert(triangles > 0 && stl.length === 84 + 50 * triangles);
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  const vertices = new Set();
  const edges = new Set();
  let volume = 0;
  for (let start = 84; start < stl.length; start += 50) {
    const values = Array.from({length: 12}, (_, i) => stl.readFloatLE(start + 4 * i));
    assert(values.every(Number.isFinite));
    assert.equal(stl.readUInt16LE(start + 48), 0);
    const points = [3, 6, 9].map(i => values.slice(i, i + 3));
    const labels = points.map(point => point.join(","));
    assert.equal(new Set(labels).size, 3);
    for (const [index, point] of points.entries()) {
      vertices.add(labels[index]);
      for (let axis = 0; axis < 3; axis++) {
        min[axis] = Math.min(min[axis], point[axis]);
        max[axis] = Math.max(max[axis], point[axis]);
      }
      const edge = labels[index] + "|" + labels[(index + 1) % 3];
      assert(!edges.has(edge));
      edges.add(edge);
    }
    const [a, b, c] = points;
    volume += (a[0] * (b[1] * c[2] - b[2] * c[1]) +
      a[1] * (b[2] * c[0] - b[0] * c[2]) +
      a[2] * (b[0] * c[1] - b[1] * c[0])) / 6;
  }
  for (const edge of edges) {
    const [a, b] = edge.split("|");
    assert(edges.has(b + "|" + a), "Unmatched oriented STL edge");
  }
  assert.equal(vertices.size - edges.size / 2 + triangles, -8);
  assert.deepEqual([...min, ...max], [-63, -35, 0, 63, 35, 8]);
  for (const sign of [-1, 1]) {
    for (const z of [0, 8]) {
      assert(vertices.has([sign * slotLength / 2, 0, z].join(",")), "Slot tip disagrees");
      for (const y of [-21, 21]) {
        assert(vertices.has([sign * 53.25, y, z].join(",")), "Mounting hole location changed");
      }
    }
  }
  assert.equal(triangles, report.triangles);
  assert(volume > 0 && Math.abs(volume - report.volume_mm3) < 1e-6);
  return {triangles, volume};
}

function checkPart(result, slotLength, protocolVersion) {
  const data = plainResult(result);
  assert.deepEqual(orderedKeys(data), [
    "edits", "example_id", "nominal_volume_mm3", "parameters", "scope", "size_mm",
    "stl_closed", "through_features", "volume_change_from_example_mm3",
  ]);
  assert(!Object.hasOwn(result, "download"));
  const revised = slotLength === 66;
  assert.equal(data.example_id, "P08");
  assert.equal(data.size_mm, "126 × 70 × 8 mm");
  assert.deepEqual(data.parameters, {
    kind: "plate", units: "mm", length: 126, width: 70, thickness: 8,
    corner_radius: 6, hole_diameter: 4.5, inset_x: 12, inset_y: 14,
    slot_length: slotLength, slot_width: 15,
  });
  assert.equal(data.stl_closed, true);
  assert.equal(data.through_features, 5);
  assert.equal(data.nominal_volume_mm3, revised ? 62270.123980 : 62750.123980);
  assert.equal(data.volume_change_from_example_mm3, revised ? -480 : 0);
  assert.deepEqual(data.edits, revised ? {slot_length: {from: 62, to: 66}} : {});

  const metaKeys = protocolVersion === CURRENT_VERSION ? [SERVER_INFO, "qcam/part"] : ["qcam/part"];
  assert.deepEqual(orderedKeys(result._meta), metaKeys);
  const payload = result._meta["qcam/part"];
  assert.deepEqual(orderedKeys(payload), ["sha256", "stl", "version", "zip"]);
  assert.equal(payload.version, 1);
  assert(typeof payload.zip === "string" && payload.zip.length <= Math.ceil(MAX_ZIP / 3) * 4);
  const archive = Buffer.from(payload.zip, "base64");
  assert(archive.toString("base64") === payload.zip, "ZIP metadata is not canonical base64");
  const sha256 = hash(archive);
  assert.equal(sha256, payload.sha256);
  const members = unzip(archive);
  const bytes = name => members.get(name).data;
  const stl = bytes("model.stl");
  const stlHash = hash(stl);
  assert.deepEqual(payload.stl, {
    bytes: stl.length, compressed: members.get("model.stl").compressed, sha256: stlHash,
  });
  assert.deepEqual(json(bytes("parameters.json")), data.parameters);
  const report = json(bytes("report.json"));
  assert.equal(report.step, null);
  assert.deepEqual(report.nominal.bounds_mm, [-63, -35, 0, 63, 35, 8]);
  assert.equal(Number(report.nominal.volume_mm3.toFixed(6)), data.nominal_volume_mm3);
  assert.equal(report.stl.closed_edges, true);
  assert.equal(report.stl.shells, 1);
  assert.equal(report.stl.through_features, 5);
  const mesh = checkStl(stl, slotLength, report.stl);
  assert.deepEqual(report.sha256, Object.fromEntries(
    MEMBERS.filter(name => name !== "report.json").map(name => [name, hash(bytes(name))])
  ));
  const png = bytes("preview.png");
  assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
  return {
    archive,
    evidence: {
      nominal_volume_mm3: data.nominal_volume_mm3, bytes: archive.length, sha256,
      preview: hash(png), stl_sha256: stlHash, stl_bytes: stl.length,
      stl_triangles: mesh.triangles, stl_volume_mm3: Number(mesh.volume.toFixed(6)),
    },
  };
}

async function checkResource(client, tool, origin) {
  const listing = await client.listResources();
  assert.equal(listing.resources.length, 1);
  assert.equal(listing.nextCursor, undefined);
  const [descriptor] = listing.resources;
  const uri = tool._meta.ui.resourceUri;
  assert.deepEqual(tool._meta.ui.visibility, ["model", "app"]);
  assert.equal(tool._meta["openai/outputTemplate"], uri);
  assert.equal(tool._meta["openai/widgetAccessible"], true);
  assert.deepEqual(tool._meta.securitySchemes, [{type: "noauth"}]);
  assert.match(uri, /^ui:\/\/qcam\/part-[0-9a-f]{16}\.html$/);
  assert.equal(descriptor.uri, uri);
  assert.equal(descriptor.mimeType, MIME);

  const {contents} = await client.readResource({uri});
  assert.equal(contents.length, 1);
  const [card] = contents;
  assert.equal(card.uri, uri);
  assert.equal(card.mimeType, MIME);
  assert.equal(card.blob, undefined);
  const meta = card._meta;
  assert.equal(meta.ui.domain, origin);
  assert.equal(meta["openai/widgetDomain"], origin);
  assert.equal(meta.ui.prefersBorder, true);
  assert.equal(meta["openai/widgetPrefersBorder"], true);
  assert.deepEqual(meta.ui.csp, {connectDomains: [], resourceDomains: []});
  assert.deepEqual(meta["openai/widgetCSP"], {connect_domains: [], resource_domains: []});
  const html = card.text;
  assert(typeof html === "string" && /<canvas[^>]*\bid="model"/.test(html));
  assert(!/<!--\s*(?:part\.css|mesh\.js|app\.js)\s*-->/.test(html));
  assert(!/<(?:frame|iframe|embed|object|base|link)\b/i.test(html), "External frame or embedded resource");
  assert(!/\s(?:src|srcset|srcdoc)\s*=/i.test(html), "External asset attribute");
  const digest = hash(html);
  assert.equal(uri, "ui://qcam/part-" + digest.slice(0, 16) + ".html");
  return {uri, sha256: digest};
}

async function run(origin, current) {
  const protocol = current ? modern : old;
  const transport = new (current ? modern : legacy).StreamableHTTPClientTransport(new URL(origin + "/mcp"));
  const client = new protocol.Client({name: "qcam-workflow", version: "1.0.0"}, {
    capabilities: {},
    ...(current ? {versionNegotiation: {mode: "pin", version: CURRENT_VERSION}} : {}),
  });
  const errors = [];
  client.onerror = error => errors.push(error.name);
  const lane = current ? "current" : "legacy";
  const protocolVersion = current ? CURRENT_VERSION : LEGACY_VERSION;
  try {
    await client.connect(transport);
    const info = client.getServerVersion();
    assert.equal(info.name, "qcam-create");
    assert.equal(info.version, "0.2.0");
    assert.equal(current ? client.getNegotiatedProtocolVersion() : transport.protocolVersion, protocolVersion);
    assert.deepEqual(client.getServerCapabilities(), {tools: {}, resources: {}});

    const {tools} = await client.listTools();
    assert.deepEqual(tools.map(tool => tool.name), ["qcam_create", "qcam_prd"]);
    for (const tool of tools) {
      assert.deepEqual(tool.annotations, {
        destructiveHint: false, openWorldHint: false, readOnlyHint: true, idempotentHint: true,
      });
      assert.equal(tool.inputSchema.additionalProperties, false);
      assert.equal(tool.outputSchema.type, "object");
    }
    const resource = await checkResource(client, tools[0], origin);

    const call = (name, args) => client.callTool({name, arguments: args});
    const search = plainResult(await call("qcam_prd", {query: "slotted travel"}));
    assert.equal(search.total, 1);
    assert.deepEqual(search.matches.map(record => record.id), ["P08"]);
    assert.equal(search.next_page, null);
    const brief = plainResult(await call("qcam_prd", {query: "P08"}));
    assert.equal(brief.example.title, "Bench Cable Guide Travel");
    assert.equal(brief.example.spec.slot_length, 62);
    assert.equal(brief.example.spec.slot_width, 15);
    assert.match(brief.example.decision, /48 mm center travel/);
    assert(!brief.example.build.includes("STEP"));

    const parts = [];
    for (const [role, slotLength] of [["A", 62], ["B", 66]]) {
      const request = role === "A" ? {example_id: "P08"} : {example_id: "P08", slot_length: slotLength};
      const start = Date.now();
      const result = await call("qcam_create", request);
      const modelMs = Date.now() - start;
      if (current) assert.deepEqual(result._meta[SERVER_INFO], info);
      const part = checkPart(result, slotLength, protocolVersion);
      parts.push({
        archive: part.archive,
        evidence: {
          version: info.version, protocol: lane, protocol_version: protocolVersion, role,
          model_ms: modelMs, verify_ms: Date.now() - start - modelMs,
          resource_sha256: resource.sha256, ...part.evidence,
        },
      });
    }
    const [a, b] = parts.map(part => part.evidence);
    assert.equal(b.nominal_volume_mm3 - a.nominal_volume_mm3, -480);
    assert(Math.abs(b.stl_volume_mm3 - a.stl_volume_mm3 + 480) < 0.001);
    assert.notEqual(a.sha256, b.sha256);
    assert.notEqual(a.stl_sha256, b.stl_sha256);

    for (const args of [{example_id: "P08", path: "other"}, {example_id: "P08", slot_length: 125.5}, {kind: "plate", length: 45}]) {
      const refused = await call("qcam_create", args);
      assert.equal(refused.isError, true);
      assert.deepEqual(refused.content.map(content => content.type), ["text"]);
      assert.equal(refused.structuredContent, undefined);
      assert.equal(refused._meta?.["qcam/part"], undefined);
    }
    assert.deepEqual(errors, []);
    console.log("PASS", lane, protocolVersion, "inline resource, two checked meshes, −480 mm³, 3 refusals");
    return {resource, parts};
  } finally {
    await client.close();
  }
}

async function main() {
  const origin = new URL(process.argv[2] || "http://127.0.0.1:49325").origin;
  const output = process.argv[3];
  const before = await run(origin, false);
  const after = await run(origin, true);
  assert.deepEqual(before.resource, after.resource);
  before.parts.forEach(({archive}, i) => {
    assert(archive.equals(after.parts[i].archive), "SDK ZIP bytes differ");
  });
  const artifacts = [...before.parts, ...after.parts];
  const stats = artifacts.map(part => part.evidence);
  if (output) {
    const options = {flag: "wx", mode: 0o600};
    for (const {archive, evidence} of artifacts) {
      fs.writeFileSync(path.join(output, evidence.protocol + "-" + evidence.role + ".zip"), archive, options);
    }
    fs.writeFileSync(path.join(output, "evidence.json"), JSON.stringify(stats, null, 2) + "\n", options);
  }
  console.log("PASS", stats.map(row => row.model_ms).join(","), "ms per create call; SDK ZIP bytes match");
}

if (require.main === module) {
  main().catch(error => {
    const message = String(error.message).replace(/#[\w-]{43}/g, "[private]").slice(0, 220);
    console.error(error.name, message, error.stack?.split("\n").slice(1, 3).join(" "));
    process.exitCode = 1;
  });
}

module.exports = {checkPart};
