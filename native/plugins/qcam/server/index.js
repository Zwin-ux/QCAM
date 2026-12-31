'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { tools, call } = require('./review.js');

const VERSION = '2026-07-28';
const LEGACY_VERSIONS = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'];
const SUPPORTED_VERSIONS = [VERSION, ...LEGACY_VERSIONS];
const PROTOCOL_VERSION = 'io.modelcontextprotocol/protocolVersion';
const CLIENT_CAPABILITIES = 'io.modelcontextprotocol/clientCapabilities';
const CLIENT_INFO = 'io.modelcontextprotocol/clientInfo';
const SERVER_INFO = 'io.modelcontextprotocol/serverInfo';
const UI_EXTENSION = 'io.modelcontextprotocol/ui';
const serverInfo = { name: 'qcam', version: '0.1.0' };
const cache = { ttlMs: 0, cacheScope: 'private' };
const resource = {
  name: 'qcam_review',
  title: 'Create Mill Review',
  uri: 'ui://qcam/review.html',
  mimeType: 'text/html;profile=mcp-app',
  _meta: { ui: { csp: {}, permissions: {} } },
};
const decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
const MAX_FRAME_BYTES = 16 * 1024;
const MAX_HTML_BYTES = 64 * 1024;
const IO_DEADLINE_MS = 5000;
const errors = {
  '-32700': 'Parse error',
  '-32600': 'Invalid request',
  '-32601': 'Method not found',
  '-32602': 'Invalid params',
  '-32603': 'Internal error',
  '-32002': 'Resource not found',
  '-32022': 'Unsupported protocol version',
};

function readAsset(name) {
  let fd;
  try {
    const flags = fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK;
    fd = fs.openSync(path.join(__dirname, name), flags);
    const stat = fs.fstatSync(fd);
    if (!stat.isFile() || stat.size < 1 || stat.size > MAX_HTML_BYTES) return undefined;
    const buffer = Buffer.alloc(stat.size + 1);
    const bytes = fs.readSync(fd, buffer, 0, buffer.length, 0);
    if (bytes !== stat.size) return undefined;
    return decoder.decode(buffer.subarray(0, bytes));
  } catch {
    return undefined;
  } finally {
    if (fd !== undefined) fs.closeSync(fd);
  }
}

function readWidget() {
  const page = readAsset('review.html');
  const schema = readAsset('summary.js');
  const marker = '/* QCAM_SUMMARY_SCHEMA */';
  if (!page?.includes(marker) || !schema || /<\/script/i.test(schema)) return undefined;
  const html = page.replace(marker, () => schema);
  return Buffer.byteLength(html) <= MAX_HTML_BYTES ? html : undefined;
}

const widget = readWidget();
const serviceCapabilities = widget === undefined
  ? { tools: {} }
  : { tools: {}, resources: {}, extensions: { [UI_EXTENSION]: {} } };
const toolsWithWidget = tools.map((tool) => ({
  ...tool,
  _meta: { ui: { resourceUri: resource.uri } },
}));

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isImplementation(value) {
  return isObject(value) && typeof value.name === 'string' && typeof value.version === 'string';
}

function isVersion(value) {
  return typeof value === 'string' && value.length === 10 && /^\d{4}-\d{2}-\d{2}$/.test(value);
}

function isId(value) {
  return Number.isSafeInteger(value) || (typeof value === 'string' && value.length <= 128);
}

function uiAvailable(capabilities) {
  const mimeTypes = capabilities?.extensions?.[UI_EXTENSION]?.mimeTypes;
  return widget !== undefined && Array.isArray(mimeTypes) && mimeTypes.includes(resource.mimeType);
}

function validateParams(params, ...names) {
  if (Object.keys(params).some((key) => key !== '_meta' && !names.includes(key))) {
    throw new TypeError();
  }
}

function failure(id, code, data) {
  return { jsonrpc: '2.0', id, error: { code, message: errors[code], data } };
}

function success(id, result, modern = false) {
  if (modern) {
    result = { ...result, resultType: 'complete', _meta: { [SERVER_INFO]: serverInfo } };
  }
  return { jsonrpc: '2.0', id, result };
}

// Retain only the UI decision from the legacy handshake. Modern requests use their own envelope.
let legacyUi;

async function dispatch({ id, method, params = {} }) {
  if (!isObject(params) || (params._meta !== undefined && !isObject(params._meta))) {
    return failure(id, -32602);
  }
  const meta = params._meta ?? {};
  const requested = meta[PROTOCOL_VERSION];
  const modern = method === 'server/discover' || requested !== undefined
    || meta[CLIENT_CAPABILITIES] !== undefined || meta[CLIENT_INFO] !== undefined;
  let withUi = legacyUi;
  if (modern) {
    const capabilities = meta[CLIENT_CAPABILITIES];
    if (!isVersion(requested) || !isObject(capabilities)
        || (meta[CLIENT_INFO] !== undefined && !isImplementation(meta[CLIENT_INFO]))) {
      return failure(id, -32602);
    }
    if (requested !== VERSION) {
      return failure(id, -32022, { supported: SUPPORTED_VERSIONS, requested });
    }
    withUi = uiAvailable(capabilities);
  }
  const cacheHints = modern ? cache : {};
  switch (method) {
    case 'server/discover':
      validateParams(params);
      return success(id, { ...cache, supportedVersions: SUPPORTED_VERSIONS,
        capabilities: serviceCapabilities }, true);
    case 'initialize': {
      if (modern) return failure(id, -32601);
      validateParams(params, 'protocolVersion', 'capabilities', 'clientInfo');
      if (legacyUi !== undefined || !isVersion(params.protocolVersion)
          || !isObject(params.capabilities) || !isImplementation(params.clientInfo)) {
        return failure(id, -32602);
      }
      const protocolVersion = LEGACY_VERSIONS.includes(params.protocolVersion)
        ? params.protocolVersion : LEGACY_VERSIONS[0];
      legacyUi = uiAvailable(params.capabilities);
      return success(id, {
        protocolVersion,
        capabilities: legacyUi ? serviceCapabilities : { tools: {} },
        serverInfo,
      });
    }
    case 'ping':
      if (modern) return failure(id, -32601);
      validateParams(params);
      return success(id, {});
    case 'tools/list':
      validateParams(params);
      if (withUi === undefined) return failure(id, -32602);
      return success(id, { ...cacheHints, tools: withUi ? toolsWithWidget : tools }, modern);
    case 'tools/call': {
      validateParams(params, 'name', 'arguments');
      const args = params.arguments === undefined ? {} : params.arguments;
      if (withUi === undefined || !isObject(args) || !tools.some((tool) => tool.name === params.name)) {
        return failure(id, -32602);
      }
      try {
        return success(id, await call(params.name, args), modern);
      } catch (error) {
        if (!(error instanceof TypeError)) throw error;
        return success(id, {
          isError: true,
          content: [{ type: 'text', text: 'Provide arguments that match the Create Mill tool schema and summary rules.' }],
        }, modern);
      }
    }
    case 'resources/list':
      validateParams(params);
      if (withUi === undefined) return failure(id, -32602);
      return success(id, { ...cacheHints, resources: withUi ? [resource] : [] }, modern);
    case 'resources/read':
      validateParams(params, 'uri');
      if (withUi === undefined || typeof params.uri !== 'string') return failure(id, -32602);
      if (!withUi || params.uri !== resource.uri) return failure(id, modern ? -32602 : -32002);
      return success(id, { ...cacheHints, contents: [{
        uri: resource.uri, mimeType: resource.mimeType, text: widget, _meta: resource._meta,
      }] }, modern);
    default:
      return failure(id, -32601);
  }
}

async function respond(frame) {
  let message;
  try {
    if (frame === null) return failure(null, -32700);
    message = JSON.parse(decoder.decode(frame));
  } catch {
    return failure(null, -32700);
  }
  if (!isObject(message) || message.jsonrpc !== '2.0' || typeof message.method !== 'string'
      || Object.keys(message).some((key) => !['jsonrpc', 'id', 'method', 'params'].includes(key))) {
    return failure(null, -32600);
  }
  if (message.id === undefined) return undefined;
  if (!isId(message.id)) return failure(null, -32600);
  try {
    return await dispatch(message);
  } catch (error) {
    return failure(message.id, error instanceof TypeError ? -32602 : -32603);
  }
}

async function sendFrame(frame) {
  const timer = setTimeout(() => process.exit(1), IO_DEADLINE_MS);
  try {
    const reply = await respond(frame);
    if (reply !== undefined) {
      await new Promise((resolve, reject) => {
        process.stdout.write(JSON.stringify(reply) + '\n', (error) => {
          if (error) reject(error);
          else resolve();
        });
      });
    }
  } finally {
    clearTimeout(timer);
  }
}

async function main() {
  // Keep one bounded frame in memory and wait for each reply to flush before consuming more.
  const frame = Buffer.alloc(MAX_FRAME_BYTES);
  let used = 0;
  let oversized = false;
  let partialTimer;
  try {
    for await (const chunk of process.stdin) {
      let offset = 0;
      while (offset < chunk.length) {
        const newline = chunk.indexOf(0x0a, offset);
        const end = newline === -1 ? chunk.length : newline;
        if (end - offset > frame.length - used) oversized = true;
        if (!oversized) {
          chunk.copy(frame, used, offset, end);
          used += end - offset;
        }
        if (newline === -1) {
          partialTimer ??= setTimeout(() => process.exit(1), IO_DEADLINE_MS);
          break;
        }
        clearTimeout(partialTimer);
        partialTimer = undefined;
        await sendFrame(oversized ? null : frame.subarray(0, used));
        used = 0;
        oversized = false;
        offset = newline + 1;
      }
    }
  } finally {
    clearTimeout(partialTimer);
  }
  if (used || oversized) await sendFrame(null);
}

process.stdout.on('error', () => process.exit(1));
main().catch(() => { process.exitCode = 1; });
