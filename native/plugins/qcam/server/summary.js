"use strict";

// Shared by the server and the inline viewer. Keep this file free of host APIs.
const SCHEMA = "qcam.review/1";
const COVERAGE_ISSUES = ["partial", "unresolved", "unsupported"];
const BLOCKER_CODES = [
  "unsupported", "invalid", "conflict", "missing_context", "limit", "cancelled", "after_end",
];

function object(properties) {
  return { type: "object", properties, required: Object.keys(properties), additionalProperties: false };
}

function integer(minimum = 0, maximum = 10_000_000) {
  return { type: "integer", minimum, maximum };
}

const count = integer();
const blockerSchema = object({ line: integer(1, 50_000), code: { enum: BLOCKER_CODES } });
const millSideSchema = object({
  lines: integer(1, 50_000), last_line: integer(0, 50_000), events: count, motions: count,
  ended: { type: "boolean" }, blocker: { oneOf: [{ type: "null" }, blockerSchema] },
  warnings: count, unassessed_lines: integer(0, 50_000),
});

function summaryKind(kind, fields) {
  return object({ schema: { enum: [SCHEMA] }, kind: { enum: [kind] }, ...fields });
}

const summarySchema = { oneOf: [
  summaryKind("design", {
    faces: integer(1), features: count, through_holes: count, blind_holes: count,
    slots: count, other_features: count,
  }),
  summaryKind("cam", {
    features: count, full: count, partial: count, unresolved: count, unsupported: count,
    unclassified_faces: count, first_issue: count, first_status: { enum: ["none", ...COVERAGE_ISSUES] },
  }),
  summaryKind("mill", { original: millSideSchema, working: millSideSchema }),
] };
// Validate the subset of JSON Schema used by the tool descriptors above.
function matches(value, schema) {
  if (schema.enum) return schema.enum.includes(value);
  if (schema.oneOf) return schema.oneOf.some((item) => matches(value, item)); // Disjoint variants.
  if (schema.type === "null") return value === null;
  if (schema.type === "boolean") return typeof value === "boolean";
  if (schema.type === "integer") {
    return Number.isInteger(value) && value >= schema.minimum && value <= schema.maximum;
  }
  if (value === null || typeof value !== "object") return false;
  const prototype = Object.getPrototypeOf(value);
  if (prototype !== Object.prototype && prototype !== null) return false;
  return Reflect.ownKeys(value).length === schema.required.length && schema.required.every((key) => {
    const field = Object.getOwnPropertyDescriptor(value, key);
    return field?.enumerable && Object.hasOwn(field, "value") && matches(field.value, schema.properties[key]);
  });
}

function validMillSide(side) {
  const { lines, last_line, events, motions, ended, blocker, warnings, unassessed_lines } = side;
  // A rejected block commits no events. The unassessed range includes that row.
  if (unassessed_lines !== lines - last_line || motions > events || warnings > motions ||
      (last_line === 0 && events !== 0) || (ended && events === motions)) return false;
  if (blocker === null) return unassessed_lines === 0;
  if (blocker.line !== last_line + 1 || blocker.line > lines) return false;
  if (blocker.code === "after_end") return ended;
  // The interpreter checks cancellation and physical limits before parsing the row.
  return !ended || blocker.code === "limit" || blocker.code === "cancelled";
}

// These relationships depend on values in other fields of the same summary.
function consistent(summary) {
  if (summary.kind === "design") {
    return summary.features === summary.through_holes + summary.blind_holes + summary.slots + summary.other_features;
  }
  if (summary.kind === "mill") return validMillSide(summary.original) && validMillSide(summary.working);
  const { features, full, partial, unresolved, unsupported, first_issue, first_status } = summary;
  if (features !== full + partial + unresolved + unsupported) return false;
  if (features === full) return first_issue === 0 && first_status === "none";
  return first_issue >= 1 && first_issue <= Math.min(full + 1, features) &&
    COVERAGE_ISSUES.includes(first_status) && summary[first_status] > 0;
}

function validSummary(value) {
  return matches(value, summarySchema) && consistent(value);
}

if (typeof module !== "undefined") module.exports = { object, summarySchema, matches, consistent, validSummary };
