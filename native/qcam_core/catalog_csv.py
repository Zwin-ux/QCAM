"""Bounded, offline inventory interchange. Only an accepted plan can append revisions."""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, replace
import io
from pathlib import Path
import re
from uuid import uuid4

from . import catalog as cat, interchange, setup_project as core

FIELDS = ("name", "reference", "category", "description", "quantity", "units")
IDENTITY = ("qcam_catalog_id", "qcam_item_id", "qcam_revision", "qcam_snapshot_sha256")
HEADERS = FIELDS + ("status",) + IDENTITY
FLAGS = ("deleted", "archived", "present", "active", "status")
ACTIONS = ("Add", "Update", "Unchanged", "Conflict", "Excluded", "Invalid")
ESCAPE = ("'", "=", "+", "-", "@", "＝", "＋", "－", "＠")


@dataclass(frozen=True)
class Source:
    path: Path
    sha256: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    delimiter: str

    @property
    def native(self):
        return "qcam_item_id" in self.headers

    @property
    def flags(self):
        return tuple(h for h in self.headers if h.casefold() in FLAGS)


def read(path):
    path = Path(path).absolute()
    cat.check(path.suffix.lower() in (".csv", ".tsv"), "Choose a CSV or TSV file.")
    data = core.read_bounded(path, cat.LIMIT)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise cat.CatalogError("Save the file as UTF-8 CSV and try again.") from None
    cat.check("\0" not in text, "Unexpected null character. Use a UTF-8 CSV file.")
    # Only count separators outside quoted headers. Never inspect free-text values to guess.
    line = re.split(r"[\r\n]", text, maxsplit=1)[0]
    cat.check(len(line) <= 64 * 204, "Header too long. Use up to 64 short column names.")
    counts = Counter("".join(line.split('"')[::2]))
    found = [s for s in (",", ";", "\t") if counts[s]]
    cat.check(len(found) <= 1, "Ambiguous header. Quote headings that contain delimiters.")
    delim = found[0] if found else ","
    interchange._quotes(text, delim)
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim, strict=True)
        headers = tuple(next(reader, ()))
        cat.check(headers and all(h and h == h.strip() and h.isprintable() and len(h) <= 100
                                 for h in headers), "Use short, nonempty column names without outer spaces.")
        cat.check(len(set(h.casefold() for h in headers)) == len(headers), "Duplicate column names.")
        if any(h.casefold().startswith("qcam_") for h in headers):
            cat.check(set(HEADERS) == set(headers), "Incomplete QCAM export. Keep all original columns.")
        rows = []
        for row in reader:
            cat.check(len(rows) < cat.MAX_EVENTS, "Split this file into batches of up to 10,000 rows.")
            rows.append(tuple(row))
    except csv.Error:
        raise cat.CatalogError("Malformed CSV or oversized field.") from None
    cat.check(rows, "The CSV contains no inventory rows.")
    return Source(path, core.digest(data), headers, tuple(rows), delim)


@dataclass(frozen=True)
class Mapping:
    name: str | None = None
    reference: str | None = None
    category: str | None = None
    description: str | None = None
    quantity: str | None = None
    units: str | None = None
    fixed_category: str | None = None
    fixed_units: str | None = None

    def columns(self):
        return {f: getattr(self, f) for f in FIELDS if getattr(self, f) is not None}


def suggest(source):
    if source.native:
        return Mapping(*FIELDS)
    by_name = {h.casefold().replace("_", " "): h for h in source.headers}

    def pick(*names):
        return next((by_name[n] for n in names if n in by_name), None)

    name = pick("name", "item name", "part name", "product name", "model", "mfr", "title",
                "description", "mpn")
    description = pick("description", "describe", "notes", "comments")
    if description == name:
        description = pick("notes", "comments")
    reference = pick("reference", "item reference", "sku", "part number", "part no",
                     "id", "code", "lcsc", "mpn")
    return Mapping(name, reference if name != reference else None, pick("category"), description,
                   pick("quantity", "qty", "stock", "on hand"), pick("units", "unit", "uom"))


@dataclass(frozen=True)
class Row:
    number: int
    action: str
    reason: str
    name: str = ""
    reference: str = ""
    details: cat.Details | None = None
    previous: cat.Snapshot | None = None
    raw_quantity: str = ""


@dataclass(frozen=True)
class Plan:
    source: Source
    mapping: Mapping
    book: cat.Catalog
    rows: tuple[Row, ...]
    identical_groups: int = 0
    possible_matches: int = 0
    reference_mode: str = "review"

    @property
    def counts(self):
        return Counter(r.action for r in self.rows)

    def apply(self, path, expected, *, updates=False, skip_issues=False):
        cat.check(type(updates) is bool and type(skip_issues) is bool)
        cat.check(not self.possible_matches or self.reference_mode != "review",
                  "Choose how to handle reference prefixes before importing.")
        if any(r.action in ("Conflict", "Invalid", "Excluded") for r in self.rows):
            cat.check(skip_issues, "Confirm the rows to skip before importing.")
        # Recheck both inputs after any native file panel or confirmation.
        if core.digest(core.read_bounded(self.source.path, cat.LIMIT)) != self.source.sha256:
            raise cat.Conflict("The source file changed. Import it again to review the new rows.")
        changes = []
        for r in self.rows:
            if r.action == "Add":
                changes.append(cat.Change(uuid4().hex, "create", r.details))
            elif r.action == "Update" and updates:
                changes.append(cat.Change(r.previous.item_id, "edit", r.details))
        return cat.save_batch(path, self.book, tuple(changes), expected)


def _excluded(data, flags):
    for header in flags:
        flag = header.casefold()
        value = data[header].casefold()
        if flag == "status":
            if value in ("inactive", "archived", "deleted", "discontinued"):
                return "Source status is " + value + "."
            cat.check(value == "active", "Unknown status. Expected active or inactive.")
        else:
            cat.check(value in ("1", "yes", "true", "0", "no", "false"),
                      "Unrecognized flag in " + header + ".")
            if (value in ("1", "yes", "true")) == (flag in ("deleted", "archived")):
                return "Excluded by the " + header + " column."
    return ""


def _restore(value):
    if value.startswith("'") and value[1:].startswith(ESCAPE):
        return value[1:]
    return value


def _duplicates(source, groups):
    """Only identical *complete* source rows with a nonempty reference can opt in."""
    issues, exact = {}, {}
    for key, numbers in groups.items():
        if len(numbers) < 2:
            continue
        rows = [source.rows[n - 2] for n in numbers]
        first = rows[0]
        where = ", ".join(str(n) for n in numbers[:4]) + ("…" if len(numbers) > 4 else "")
        kind = {"ref": "reference", "id": "item ID", "unkeyed": "name without a reference"}[key[0]]
        reason = f"Repeated {kind} in rows {where}."
        if all(len(row) == len(source.headers) for row in rows):
            # Include even unmapped columns, so different vendor records cannot silently collapse.
            diff = [h for i,h in enumerate(source.headers) if any(r[i] != first[i] for r in rows)]
            if diff:
                reason += " Differences in " + ", ".join(diff[:4]) + ("…" if len(diff) > 4 else ".")
            elif key[0] == "ref" and not source.native:
                exact[key] = numbers[0]
                reason += " All source columns match."
        issues[key] = reason
    return issues, exact


def _prefix_candidates(records, refs, flags):
    """Identify possible *existing* items. A prefix difference alone is never an identity."""
    # No number conversion: 0123 and 123 must remain separate. Compare a bare code
    # with a prefixed code, never two different prefixes. Direct references win.
    pattern = re.compile(r"[a-zA-Z]{1,8}[-_]?([0-9]+)")
    prefixed = defaultdict(list)
    for key in refs:
        match = pattern.fullmatch(key)
        if match:
            prefixed[match[1]].append(key)
    candidates = {}
    for number, _, data, _, _, _, ref in records:
        if not ref or len(ref) > 60 or ref.casefold() in refs:
            continue
        match = pattern.fullmatch(ref)
        if match and match[1] in refs:
            choices = (match[1],)
        elif ref in prefixed:
            choices = prefixed[ref]
        else:
            continue
        try:
            if _excluded(data, flags):
                continue
        except (KeyError, cat.CatalogError):
            continue
        candidates[number] = choices[0] if len(choices) == 1 else None
    return candidates


def _stock_row(number, entry, values, mapping, origin):
    """A stock refresh can only change a known count on an existing identity."""
    before = entry.current
    prior = before.details
    mark = f"{origin} → {prior.reference}" if origin != prior.reference else prior.reference
    def hold(reason):
        return Row(number, "Conflict", mark + "    " + reason,
                   values.get("name", "")[:100], origin, raw_quantity=values.get("quantity", "")[:32])
    if not values.get("name"):
        return hold("Map the item name to check the match.")
    if values["name"] != prior.name:
        return hold("Catalog has a different name.    " + prior.name)
    unit = mapping.fixed_units or values.get("units")
    if not unit:
        return hold("Choose source units to compare with Catalog.")
    if unit != prior.units:
        return hold("Units differ. Catalog uses " + (prior.units or "unknown units") + ".")
    if not values.get("quantity"):
        return hold("Missing quantity. The stored count will stay unchanged.")
    details = replace(prior, quantity=values["quantity"])
    kind = "Unchanged" if details == prior else "Update"
    note = ("Same count." if kind == "Unchanged" else
            "Revision " + before.revision + " → " + cat.letter(before.version + 1))
    return Row(number, kind, mark + "    " + note, prior.name, prior.reference, details, before)


def review(source, mapping, book, *, keep_one=False, reference_mode="review"):
    cat.check(reference_mode in ("review", "distinct", "stock"), "Unknown reference policy.")
    cat.check(not source.native or reference_mode == "review", "Keep QCAM identities intact.")
    cat.check(type(keep_one) is bool)
    columns = mapping.columns()
    flags = source.flags
    cat.check(mapping.name or mapping.reference, "Map a name or reference to preview the rows.")
    cat.check(len(set(columns.values())) == len(columns) and
              set(columns.values()).issubset(set(source.headers) - set(flags)),
              "Choose a different source column for each field.")
    cat.check(not source.native or mapping == Mapping(*FIELDS), "Keep QCAM columns together.")
    cat.check(not (mapping.fixed_category and mapping.category or mapping.fixed_units and mapping.units),
              "Use a column or a fixed value per field.")
    entries = book.entries()
    refs = {e.current.details.reference.casefold(): e for e in entries.values()
            if e.current.details.reference}
    names = {}
    for e in entries.values():
        names.setdefault(e.current.details.name.casefold(), []).append(e)
    records, groups = [], defaultdict(list)
    for number, row in enumerate(source.rows, 2):
        data = dict(zip(source.headers, row))
        values = {field: data.get(h, "") for field, h in columns.items()}
        if source.native:
            values = {k: _restore(v) for k, v in values.items()}
        name = values.get("name", "")
        ref = values.get("reference", "")
        keys = []
        if ref.strip():
            keys.append(("ref", ref.strip().casefold()))
        elif name.strip() and not source.native:
            keys.append(("unkeyed", name.strip().casefold()))
        if source.native:
            keys.append(("id", data.get("qcam_item_id")))
        for key in keys:
            groups[key].append(number)
        records.append((number, row, data, values, keys, name, ref))

    candidates = _prefix_candidates(records, refs, flags) if refs and not source.native else {}
    if reference_mode == "stock":
        cat.check(mapping.reference and mapping.name and mapping.quantity,
                  "Stock updates require reference, name and quantity columns.")
        # A literal and prefixed input targeting the same item must conflict together.
        for number, _, _, _, keys, _, _ in records:
            if candidates.get(number):
                target = ("ref", candidates[number])
                keys.append(target)
                groups[target].append(number)
    issues, exact = _duplicates(source, groups)

    def assess(number, row, data, values, keys, name, ref):
        def issue(action, reason):
            return Row(number, action, reason, name[:100], ref[:60],
                       raw_quantity=values.get("quantity", "")[:32])
        if len(row) != len(source.headers):
            return issue("Invalid", "Wrong number of columns.")
        reason = _excluded(data, flags)
        if reason:
            return issue("Excluded", reason)
        for key in keys:
            if key in issues:
                if not keep_one or key not in exact:
                    return issue("Conflict", issues[key])
                if number != exact[key]:
                    return issue("Excluded", f"Exact copy of row {exact[key]}. Only the first row is considered.")
        entry = refs.get(ref.casefold()) if ref else None
        if number in candidates and reference_mode != "distinct":
            key = candidates[number]
            if not key:
                return issue("Conflict", "Several catalog references share these digits.")
            entry = refs[key]
            if reference_mode == "review":
                return issue("Conflict", f"{ref} may refer to {entry.current.details.reference}. "
                            "Compare the item names before updating stock.")
        same = False
        if source.native:
            same = cat.identifier(data["qcam_catalog_id"]) == book.catalog_id
            key = cat.identifier(data["qcam_item_id"])
            cat.check(re.fullmatch("[A-Z]{1,3}", data["qcam_revision"]) and
                      re.fullmatch("[a-f0-9]{64}", data["qcam_snapshot_sha256"]), "Invalid revision fields.")
            if same:
                target = entries.get(key)
                if (not target or target.current.revision != data["qcam_revision"] or
                        target.current.sha256 != data["qcam_snapshot_sha256"]):
                    return issue("Conflict", "Unknown ID or stale revision. Export the current catalog again.")
                if ref != target.current.details.reference:
                    return issue("Conflict", "Use Edit in Catalog to change an existing reference.")
                entry = target
            elif key in entries:
                return issue("Conflict", "This ID belongs to a different catalog.")
        if entry and entry.archived:
            return issue("Conflict", "Archived item. Restore in Catalog before revising it.")
        if reference_mode == "stock":
            if not entry:
                return issue("Excluded", "No existing reference. Stock updates never create items.")
            return _stock_row(number, entry, values, mapping, ref)
        previous = entry.current if entry else None
        merged = {f: getattr(previous.details, f) if previous else "" for f in FIELDS}
        merged.update(values)
        if mapping.fixed_category:
            merged["category"] = mapping.fixed_category
        if mapping.fixed_units:
            merged["units"] = mapping.fixed_units
        for key in ("quantity", "units"):
            merged[key] = merged[key] or None
        merged["description"] = merged["description"].replace("\r\n", "\n").replace("\r", "\n")
        details = cat.Details(**merged)
        if not previous and not ref and names.get(name.casefold()):
            matches = names[name.casefold()]
            if len(matches) == 1 and not matches[0].archived and matches[0].current.details == details:
                previous = matches[0].current
            else:
                return issue("Conflict", "Name already exists. Supply a reference to match an item.")
        if previous and previous.details == details:
            kind, note = "Unchanged", "Already in this catalog."
        elif previous and source.native and not same:
            return issue("Conflict", "Reference belongs to another catalog. Review it manually.")
        elif previous:
            kind = "Update"
            note = "Revision " + previous.revision + " → " + cat.letter(previous.version + 1)
        else:
            kind, note = "Add", "New item ID and revision A."
        return Row(number, kind, note, details.name, ref, details, previous)

    results = []
    for record in records:
        try:
            results.append(assess(*record))
        except cat.CatalogError as exc:
            results.append(Row(record[0], "Invalid", str(exc), record[-2][:100], record[-1][:60]))
    eligible = {r.number for r in results if r.action not in ("Invalid", "Excluded")}
    return Plan(source, mapping, book, tuple(results), sum(n in eligible for n in exact.values()),
                len(candidates), reference_mode)


def export(path, catalog_path, stamp, keys):
    """Export the latest revisions in display order. Never overwrite any existing file."""
    path = Path(path)
    cat.check(path.suffix.lower() == ".csv", "Choose a .csv filename.")
    cat.check(not path.resolve().is_relative_to(Path(__file__).resolve().parents[1]),
              "Choose a folder outside the application.")
    entries = cat.decode(cat.current(catalog_path, stamp)).entries()
    cat.check(keys and len(keys) == len(set(keys)) and set(keys) <= entries.keys(),
              "Select current items to export.")
    output = io.StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(HEADERS)
    for key in keys:
        entry = entries[key]
        snap = entry.current
        fields = [getattr(snap.details, f) or "" for f in FIELDS]
        escaped = ["'" + v if v.startswith(ESCAPE) else v for v in fields]
        writer.writerow(escaped + ["archived" if entry.archived else "active",
                                   snap.catalog_id, key, snap.revision, snap.sha256])
    raw = output.getvalue().encode("utf-8-sig")
    cat.check(len(raw) <= cat.LIMIT, "Export exceeds 8 MiB. Narrow the filters and retry.")
    cat.current(catalog_path, stamp)
    return core._write_snapshot(path, raw, None, cat.LIMIT)
