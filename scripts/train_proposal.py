"""Rebuild the experimental proposal order using only synthetic OCCT runs."""
import json
import math
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from desktop.geometry import proposal, sweep


def jobs(seed, count, holdout):
    rng = random.Random(seed)
    part = sweep.block([-24, -16, 0, 24, 16, 8])
    for _ in range(count):
        d = rng.choice([5, 7] if holdout else [4, 6, 8])
        depth = rng.uniform(2, 10)
        rise = rng.uniform(6, 24)
        offset = rng.uniform(d/2 + 0.1, 14)
        x = rng.uniform(-16, 16)
        stock = [-24, -16, 0, 24, 16, 10+depth]
        fixture = [x, 16, 0, x+2, 22, 10+rise]
        y = 16-offset
        start, end = [-42, y, 10], [42, y, 10]
        if holdout:
            # A different family of paths. Some diagonal passes only
            # intersect the fixture's bounding box in the coarse model.
            start[1] -= 12
            end[1] += min(8, offset-d/2-0.05)
        job = dict(part="synthetic", stock=stock, fixtures=[dict(name="Jaw", bounds=fixture)],
                   start=start, moves=[dict(mode="cut", end=end)])
        rows = []
        for _ in range(4):
            flute = rng.uniform(3, 14)
            tool = dict(diameter=d, shank_diameter=d, flute=flute,
                        projection=rng.uniform(flute+1, 29), holder_diameter=24, holder_length=18)
            report = sweep.simulate(dict(job, tool=tool), part)
            rows.append((proposal.features(job, tool), int(report["moves"][-1]["hit"] is None),
                         tool["projection"]))
        yield rows


def fit(groups):
    samples = [pair for group in groups for pair in group]
    weights = [0.0]*4
    for _ in range(800):
        gradient = [0.0]*4
        for x, label, _ in samples:
            logit = sum(w*v for w, v in zip(weights, x))
            residual = label - 1/(1+math.exp(-logit))
            for i, v in enumerate(x):
                gradient[i] += residual*v
        weights = [w+0.5*(g/len(samples)-0.003*w) for w, g in zip(weights, gradient)]
    return [round(w, 8) for w in weights]


def evaluate(groups, weights):
    # Compare against source order only on jobs with differing outcomes.
    mixed = [g for g in groups if 0 < sum(y for _, y, _ in g) < len(g)]
    def rank(pair):
        return sum(w*v for w, v in zip(weights, pair[0]))
    return dict(mixed_jobs=len(mixed), first_row_completed=sum(g[0][1] for g in mixed),
                longest_completed=sum(max(g, key=lambda row: row[2])[1] for g in mixed),
                minimum_gap_completed=sum(max(g, key=lambda row: row[0][-1])[1] for g in mixed),
                proposal_completed=sum(max(g, key=rank)[1] for g in mixed))


def train():
    training = list(jobs(944, 80, False))
    weights = fit(training)
    holdout = list(jobs(164, 40, True))
    return dict(model="synthetic-sweep-logit/1", weights=weights, training_jobs=len(training),
                holdout_jobs=len(holdout), tools_per_job=4, **evaluate(holdout, weights))


if __name__ == "__main__":
    print(json.dumps(train(), indent=2))
