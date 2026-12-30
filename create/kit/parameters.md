# Dimensional guide

One part per request. Use a flat JSON object with `kind` and `units`. All dimensions use one unit, `mm` or `in`. A count is an integer. No names, paths, expressions or custom code. The export uses millimetres. Size is limited to 500 mm per dimension. Material thickness is at least 1 mm. The 0.5 mm minimum mathematical gaps keep features distinct. Actual manufacturability needs a separate assessment.

## Plate

Require `length` on X, `width` on Y and `thickness` on Z. The origin is the center of the underside. Optional `corner_radius` trims all four corners. Leave 1 mm of flat edge. A positive radius is at least 0.5 mm. To add four through holes give `hole_diameter` and the center distances from both edges, `inset_x` and `inset_y`. Keep each inset at least the outside radius plus the hole radius plus 0.5 mm. A centered slot runs along X. Give the full end-to-end `slot_length` and `slot_width`. Length must exceed width by at least 0.5 mm. Omit both sizes for a plain center.

```json
{"kind":"plate","length":100,"width":60,"thickness":8,"corner_radius":6,"hole_diameter":5,"inset_x":10,"inset_y":10,"slot_length":36,"slot_width":10,"units":"mm"}
```

## Circular flange

Require `diameter` and `thickness`. The origin is the center of the underside. An optional `bore_diameter` cuts the central hole. Add a regular bolt pattern with `bolt_count` from 3 to 16, `bolt_circle` as pitch diameter and `hole_diameter` as the diameter of each through hole. Count counterclockwise from +X. Omit all pattern fields for an uninterrupted disk or ring.

```json
{"kind":"flange","diameter":80,"thickness":8,"bore_diameter":32,"bolt_circle":60,"bolt_count":6,"hole_diameter":6,"units":"mm"}
```

## Right angle

Require `length` along X, `width` as the overall Y dimension, `height` as the overall Z dimension and uniform `thickness`. A square inside corner joins the base at Z = 0 to the upright at Y = 0. X centers at zero. A pair of holes on each leg uses `hole_diameter` and `inset_x` from each X end. Their other coordinates are midway along each exposed flat. Base holes are parallel to Z. Upright holes are parallel to Y. Leave 1 mm of flat material beyond the shared corner on each leg.

```json
{"kind":"angle","length":80,"width":40,"height":50,"thickness":6,"hole_diameter":6,"inset_x":12,"units":"mm"}
```

Holes, bores and slots have a minimum diameter or width of 1 mm. Leave 0.5 mm between neighboring features, openings and walls. Check the preview before revising. For any other geometry, explain the limitation and keep unmodeled features in the PRD.
