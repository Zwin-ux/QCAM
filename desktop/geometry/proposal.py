"""Local proposal order only. Every eligible assembly still needs a full sweep."""

# scripts/train_proposal.py, synthetic-sweep-logit/1
WEIGHTS = (-0.50582921, 1.16717266, 0.56359852, 5.31090153)


def features(job, tool):
    # Coarse bounding boxes are cheap and deliberately imperfect. They
    # disregard existing channels, corner distances and the actual STEP faces.
    diameter = tool["diameter"]
    start = job["start"]
    margins = [2.0, 2.0]
    for move in job["moves"]:
        end = move["end"]
        for i, (offset, radius) in enumerate(((tool["flute"], tool["shank_diameter"]/2),
                                             (tool["projection"], tool["holder_diameter"]/2))):
            for box in [job["stock"]] + [f["bounds"] for f in job["fixtures"]]:
                if all(max(start[k], end[k])+radius >= box[k] and
                       min(start[k], end[k])-radius <= box[k+3] for k in (0, 1)):
                    gap = min(start[2], end[2]) + offset - box[5]
                    margins[i] = min(margins[i], max(-2.0, gap/diameter))
        start = end
    return (1.0, *margins, min(margins))


def score(job, tool, weights):
    # A logistic model's logit preserves order. Never display it as a
    # probability of safety, or use it to veto a geometry result.
    return sum(w*x for w, x in zip(weights, features(job, tool)))
