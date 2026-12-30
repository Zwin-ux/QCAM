# Engineering prompt & decision register

An engineer should be able to paste each PRD brief into a chat, make a specific decision and prove or disprove one measurable claim, with a matching real CAD example. The integrator adds a separate build prompt with all dimensions from the spec, checked CAD metrics, a model viewer, preview and downloads. Create original, distinct engineering situations and product tradeoffs. No company claims, sales copy, decorative part names or real customer data.

Write a single JSON array of objects in docs/{kind}.json with exactly the following fields.

- id, string P01 to P40 plate, F01 to F30 flange, A01 to A30 angle, ascending.
- title, compact specific title case or sentence case, 3 to 8 words. No repetition.
- stage, one of Discovery, Interface, Trade study, Prototype, Verification, Change, Handoff. Distribute cases across all seven, minimum three per stage in each file.
- role, short natural job role such as "Mechanical designer" or "Metrology engineer".
- need, 1 short sentence explaining the user's real situation and constraint.
- prompt, a standalone copyable product requirements prompt. Write as an engineer in plain English. Distinct, concrete 40–95 words. Ask for a specific useful PRD output appropriate to the stage, include scenario, key numbers with units and relevant constraints aligned precisely to the dimensions and decision below. Include a test, risk, unresolved issue or acceptance target. Cover different tasks such as elicitation, prioritization, variants, error cases, interface contract, pilot, scope, verification matrix, traceability, revision. Do not always request the same deliverable.
- decision, 1 or 2 short sentences recording the proposed decision and its rationale for this particular example.
- alternative, rejected or deferred option and the specific tradeoff, 1 or 2 sentences.
- check, an objective test anyone could carry out and its expected numeric result with units. Base this on reproducible measurements in this actual model, align it with the PRD and avoid tests that require invented field outcomes. Use realistic stated tolerances where meaningful.
- spec, object compatible with engine/schema.py validate, kind as assigned and units "mm" plus full applicable keys including zero values for absent features. All geometry must pass. Vary meaningful feature sets including at least one part without holes. Models are simple idealized geometry, no load, thermal, production, compliance or safety certification. Avoid any medical, security, weapons, driving machinery or safety-critical applications.

Write polished, direct copy. No semicolons or colons in prose. No filler, repetitive template substitution, clichés, "X not Y" framing, buzzwords or implied actual customer validation. Keep units and axes clear, use ×, ± or Ø when helpful. Keep acceptance math honest, sanity check every single record for dimensional consistency. Run a local isolated check of syntax, unique spec, stage counts and schema validity with no Qt or network.
