"use strict";

const { once } = require("node:events");
const { lstat, realpath } = require("node:fs/promises");
const { Socket } = require("node:net");
const path = require("node:path");
const { performance } = require("node:perf_hooks");

const MAX_BYTES = 4096;
const READ_MS = 1500;
const { object, summarySchema, matches, consistent, validSummary } = require("./summary.js");
const reviewArgs = object({});
const compareArgs = object({ before: summarySchema, after: summarySchema });
const annotations = { readOnlyHint: true, idempotentHint: true, openWorldHint: false };

const tools = [
  {
    name: "qcam_review",
    title: "Read shared Create Mill review",
    description: "Read the current Design, CAM or Virtual Mill summary explicitly shared in Create Mill.",
    annotations,
    inputSchema: reviewArgs,
  },
  {
    name: "qcam_compare",
    title: "Compare Create Mill summaries",
    description: "Compare two supplied qcam.review/1 summaries of the same kind without contacting Create Mill.",
    annotations,
    inputSchema: compareArgs,
  },
];

function keyCount(value) {
  if (value === null || typeof value !== "object") return 0;
  return Object.values(value).reduce((total, child) => total + 1 + keyCount(child), 0);
}

function decodeSnapshot(bytes) {
  if (bytes.length === 0 || bytes.indexOf(10) !== bytes.length - 1 || bytes.some((byte) => byte > 127)) {
    throw new Error("Invalid review framing");
  }
  const line = bytes.toString("ascii");
  const summary = JSON.parse(line);
  if (!validSummary(summary)) throw new Error("Invalid review summary");

  // JSON.parse collapses duplicate keys. Count all source keys, skipping over quoted strings.
  const encodedKeys = [...line.matchAll(/"(?:\\.|[^"\\])*"(\s*:)?/g)].filter((token) => token[1]).length;
  if (encodedKeys !== keyCount(summary)) throw new Error("Duplicate review field");
  return summary;
}

async function endpointIdentity(home, folder, endpoint, uid) {
  // Check parent directories before resolving the endpoint so known symlinks are never followed.
  const homeInfo = await lstat(home, { bigint: true });
  if (!homeInfo.isDirectory() || homeInfo.uid !== uid || (homeInfo.mode & 0o022n) !== 0n ||
      await realpath(home) !== home) {
    throw new Error("Invalid review home");
  }
  const folderInfo = await lstat(folder, { bigint: true });
  if (!folderInfo.isDirectory() || folderInfo.uid !== uid || (folderInfo.mode & 0o7777n) !== 0o700n) {
    throw new Error("Invalid review folder");
  }
  const socketInfo = await lstat(endpoint, { bigint: true });
  if (!socketInfo.isSocket() || socketInfo.uid !== uid || socketInfo.nlink !== 1n ||
      (socketInfo.mode & 0o7777n) !== 0o600n) {
    throw new Error("Invalid review endpoint");
  }
  return [homeInfo, folderInfo, socketInfo];
}

async function readSnapshot() {
  const deadline = performance.now() + READ_MS;
  const home = process.env.HOME;
  if (!home || !path.isAbsolute(home) || typeof process.geteuid !== "function") {
    throw new Error("Local review home unavailable");
  }
  const uid = BigInt(process.geteuid());
  const folder = path.join(home, ".qcam-link");
  const endpoint = path.join(folder, "review.sock");
  const socket = new Socket();
  let finished = false;
  let timer;
  const expired = () => new Error("Review read deadline exceeded");
  const interrupted = new Promise((_, reject) => {
    socket.on("error", reject);
    timer = setTimeout(() => reject(expired()), Math.max(0, deadline - performance.now()));
  });

  async function receive() {
    const initial = await endpointIdentity(home, folder, endpoint, uid);
    if (finished || performance.now() >= deadline) throw expired();
    socket.connect(endpoint);
    await once(socket, "connect");

    // The same-account boundary permits imitation. Rechecks reject path replacements.
    async function confirmEndpoint() {
      const current = await endpointIdentity(home, folder, endpoint, uid);
      if (!current.every((info, index) => info.dev === initial[index].dev && info.ino === initial[index].ino)) {
        throw new Error("Review endpoint changed");
      }
      if (finished || performance.now() >= deadline) throw expired();
    }

    await confirmEndpoint();
    const chunks = [];
    let size = 0;
    for await (const chunk of socket) {
      size += chunk.length;
      if (size > MAX_BYTES) throw new Error("Review response too large");
      if (performance.now() >= deadline) throw expired();
      chunks.push(chunk);
    }
    if (!socket.readableEnded || socket.errored) throw new Error("Incomplete review response");
    await confirmEndpoint();
    return decodeSnapshot(Buffer.concat(chunks, size));
  }

  try {
    return await Promise.race([interrupted, receive()]);
  } finally {
    finished = true;
    clearTimeout(timer);
    socket.destroy();
  }
}

function describe(after, before) {
  const pair = (next, previous) => before ? `${previous} → ${next}` : `${next}`;
  const counts = (labels, current = after, prior = before) => Object.entries(labels)
    .map(([key, label]) => `${label} ${pair(current[key], prior?.[key])}`).join(", ");
  const heading = before ? "Before → after. " : "";
  const identity = before ? " Confirm source identity in Create Mill before attributing changes to a revision." : "";

  if (after.kind === "design") {
    return heading + `Design recognition. ${counts({
      faces: "Faces", features: "features", through_holes: "through holes", blind_holes: "blind holes",
      slots: "slots", other_features: "other features",
    })}. In Create Mill Design, use Review brief to inspect the recognized groups and browse individual faces. ` +
      "This summary covers recognition on one primary STEP. Dimensions, material and machining remain unassessed." + identity;
  }
  if (after.kind === "cam") {
    const firstIssue = (summary) => summary.first_issue ? `feature ${summary.first_issue} (${summary.first_status})` : "none";
    return heading + `CAM coverage. ${counts({
      features: "Features", full: "full", partial: "partial", unresolved: "unresolved",
      unsupported: "unsupported", unclassified_faces: "unclassified faces",
    })}. First non-full result ${pair(firstIssue(after), before && firstIssue(before))}. ` +
      "In Create Mill, open CAM, filter by coverage and use Show feature to inspect an opening. This summary covers nominal openings. " +
      "Other faces and physical clearance remain unassessed." + identity;
  }

  const millSide = (key, label) => {
    const current = after[key];
    const prior = before?.[key];
    const end = (side) => side.ended ? "seen" : side.blocker ? "unassessed" : "missing";
    const blocker = (side) => side.blocker ? `${side.blocker.code} at line ${side.blocker.line}` : "none reported";
    return `${label}. ${counts({
      lines: "Lines", last_line: "last line", events: "events", motions: "motions",
      warnings: "warnings", unassessed_lines: "unassessed lines",
    }, current, prior)}, end marker ${pair(end(current), prior && end(prior))}, ` +
      `blocker ${pair(blocker(current), prior && blocker(prior))}.`;
  };
  return heading + `Virtual Mill. ${millSide("original", "Original")} ${millSide("working", "Working")} ` +
    "In Create Mill, open Mill and choose Path review to inspect the original and working paths and any blocker. " +
    "This summary covers virtual path interpretation. Setup, stock, controller behavior and actual motion remain unassessed." + identity;
}

function result(text, structuredContent) {
  const content = [{ type: "text", text }];
  if (structuredContent) content.push({ type: "text", text: JSON.stringify(structuredContent) });
  return structuredContent ? { content, structuredContent } : { isError: true, content };
}

async function call(name, args) {
  if (name === "qcam_review") {
    if (!matches(args, reviewArgs)) throw new TypeError("qcam_review accepts an empty object.");
    let summary;
    try {
      summary = await readSnapshot();
    } catch {
      return result("No verified Create Mill review is available. In Create Mill, open a supported view and choose " +
        "Code → Share review → Share for 10 minutes, then retry.");
    }
    return result(describe(summary), { summary });
  }
  if (name === "qcam_compare") {
    if (!matches(args, compareArgs) || !consistent(args.before) || !consistent(args.after) ||
        args.before.kind !== args.after.kind) {
      throw new TypeError("qcam_compare requires valid before and after summaries of the same kind.");
    }
    const { before, after } = args;
    return result(describe(after, before), { before, after });
  }
  throw new TypeError("Unknown Create Mill tool.");
}

module.exports = { tools, call };
