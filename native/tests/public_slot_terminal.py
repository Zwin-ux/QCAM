"""Check the local terminal's verified slot preview through a real independent process."""
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
PART = "a028b681e9aa899326a5f32d244c432665659507f1b53c208d6fd3dba28c684f"
LIBRARY = "fa2c6aec2d7214a212b0a53800e133640a229f97aea6bc014d1b118abc8cc3ac"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    short, libraries = (Path(x).resolve(strict=True) for x in sys.argv[1:])
    carbide = libraries / "Carbide3D.json"
    assert digest(short) == PART and digest(carbide) == LIBRARY
    with TemporaryDirectory(prefix="qcam-slot-cli-") as temp:
        root = Path(temp)
        model = root / "Plate $10 (local)'s.step"
        library = root / "Local copy & export.json"
        model.write_bytes(short.read_bytes())
        library.write_bytes(carbide.read_bytes())

        def command(action, *args, ok=True):
            result = subprocess.run(
                [sys.executable, "-IB", ROOT / "tools/spindle.py", action, "--part", model,
                 "--library", library, *args], cwd=root, stdin=subprocess.DEVNULL,
                capture_output=True, timeout=70, text=True)
            assert not result.stderr and result.returncode == (0 if ok else 2), (action, result.returncode)
            for secret in (str(root), str(ROOT), model.name, library.name, "ISO-10303-21", "Local copy"):
                assert secret not in result.stdout
            assert len(result.stdout.splitlines()) == 1
            item = json.loads(result.stdout)
            assert set(root.iterdir()) == {model, library}
            assert digest(model) == PART and digest(library) == LIBRARY
            if ok:
                assert item["command"] == action
            else:
                assert set(item) == {"error"} and item["error"]
            return item

        report = command("analyze")
        hashes = report["sources_sha256"]
        assert hashes["part"] == PART and hashes["library"] == LIBRARY
        slot, = [r for r in report["features"] if r["feature_key"] == "slot:0"]
        assert slot["feature"] == 10 and slot["row"] == 5 and slot["kind"] == "Through slot"
        assert math.isclose(slot["length_mm"], 8.686291501015, abs_tol=1e-7)
        pins = ["--part-sha256", PART, "--library-sha256", LIBRARY]
        request = ["--feature", "10", "--length", "10.686292"]
        result = command("preview-slot", *pins, *request)
        assert result == command("preview-slot", *pins, *request)
        assert result["sources_sha256"] == hashes and result["original"] == slot
        revised = result["revised"]
        child = result["revised_sources_sha256"]
        assert child["library"] == LIBRARY
        for field in ("part", "geometry"):
            assert hashes[field] != child[field] and len(bytes.fromhex(child[field])) == 32
        assert revised["kind"] == "Through slot" and revised["row"] == 5
        assert revised["slot_sweep"]["mode"] == "offset" and revised["status"] == "full"
        assert math.isclose(revised["slot_sweep"]["center_offset_mm"], .4125, abs_tol=1e-7)
        assert math.isclose(revised["length_mm"], 10.686292, abs_tol=1e-7)
        assert math.isclose(revised["width_mm"], 4., abs_tol=1e-7)
        assert math.isclose(result["volume_reduction_mm3"], 10 * (10.686292 - slot["length_mm"]),
                            abs_tol=1e-6)
        assert result["features"] == 21 and result["original_covered"] == result["revised_covered"] == 20
        assert "No file published" in result["scope"]
        for bad in (request, pins[:2] + request, pins[2:] + request,
                    [*pins[:1], LIBRARY, *pins[2:], *request], [*pins[:3], PART, *request],
                    [*pins, "--feature", "1", "--length", "16"],
                    [*pins, "--feature", "22", "--length", "16"],
                    [*pins, *request[:3], "0"], [*pins, *request[:3], "nan"],
                    [*pins, *request[:3], "8.686292"], [*pins, *request[:3], "16.686292"],
                    [*pins, *request[:3], "56.686292"], [*pins, *request, "--output", model]):
            command("preview-slot", *bad, ok=False)
    assert digest(short) == PART and digest(carbide) == LIBRARY
    print("PASS pinned terminal slot preview, deterministic study, no publication and refusals")


if __name__ == "__main__":
    main()
