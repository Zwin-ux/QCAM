"""Exercise the compiled Metal reader with two real, same-sized manual meshes. No Qt."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "engine"), str(root / "tests")]
    from studio import design_build
    from studio.project_camera import ProjectCamera
    import design_plan
    from test_design_pair import plate

    shader = root / "studio/Assembly.metal"
    renderer = args.renderer.resolve(strict=True)
    manifest = dict(
        view=(-90, 90),
        bodies=[dict(box=[-50, -30, 0, 50, 30, 8], group=0, explode=(0, 0, 0))],
        groups=["Part"],
        editable=dict(id=0),
    )
    lens = ProjectCamera(manifest).pack(320, 216)
    lens[:2] = [320, 216]
    lens[21] |= 2 | 4  # Draw edges with the manual workspace lighting.
    packet = json.dumps(lens).encode() + b"\n"

    with TemporaryDirectory(prefix="qcam-design-metal-") as scratch:

        def draw(path, *digest, refuse=False):
            run = subprocess.run(
                [renderer, shader, path, *digest],
                env={},
                cwd=scratch,
                input=packet,
                capture_output=True,
                timeout=30,
            )
            if refuse:
                assert run.returncode == 1 and not run.stdout and run.stderr == b"input", run.stderr[:128]
            else:
                assert run.returncode == 0 and len(run.stdout) == 320 * 216 * 4, run.stderr[:128]
            return run.stdout

        def model(length):
            folder = Path(scratch) / str(length)
            folder.mkdir()
            receipt = design_build.build(design_plan.loads(plate(length).decode()), folder)
            return (folder / "part.mesh").read_bytes(), receipt["mesh"]

        before, old = model(36)
        after, new = model(44)
        assert len(before) == len(after) and old != new
        shown = Path(scratch) / "shown.mesh"
        shown.write_bytes(before)
        original = draw(shown, old)
        shown.write_bytes(after)
        draw(shown, old, refuse=True)
        draw(shown, refuse=True)
        draw(shown, "0" * 64, refuse=True)
        revised = draw(shown, new)
        assert original != revised
        alias = Path(scratch) / "alias.mesh"
        alias.symlink_to(shown.name)
        draw(alias, new, refuse=True)
        draw("--build", new, refuse=True)
        print(
            "PASS Metal rendered both checked slot revisions and refused a same-size swap, absent or wrong identity, symlink and unexpected stream input"
        )


if __name__ == "__main__":
    main()
