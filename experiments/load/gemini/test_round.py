import round as r

files, wanted = r.parse(
    "hi\n=== FILE: experiments/load/a.py ===\n````python\nx = 'đ'\n````\n=== END FILE ===\n"
    "=== SEND: README.md ===\n"
)
assert files == {"experiments/load/a.py": "x = 'đ'\n"} and wanted == ["README.md"], (files, wanted)
try:
    r.parse("=== FILE: experiments/load/a.py ===\nx")
    raise AssertionError("cut-off reply accepted")
except r.Stop:
    pass
for p in ("experiments/load/k6/a.js", "docs/benchmarks/load-test.md"):
    assert r.allowed(p), p
for p in (
    "experiments/load/../../a", "experiments/load/results/x.json", "README.md", "C:/x",
    "experiments\\load\\a.py", "experiments/load/.data/b", "experiments/load/results./x",
    "/experiments/load/a", "experiments/load/gemini/round.py",
):  # fmt: skip
    assert not r.allowed(p), p

r.check_compose()
path = r.REPO / r.LOAD / "compose.yaml"
original = path.read_bytes()
try:
    for old, new in (
        (b'["./:/load:ro"]', b'["C:/Users:/load"]'),
        (b"    cpus: 1\n", b"    privileged: true\n    cpus: 1\n"),
        (b"${FAKE_BATCH_DELAY:-0.3}", b"${USERPROFILE}"),
        (b'"18000:8080"', b'"5432:5432"'),
    ):
        assert old in original.replace(b"\r\n", b"\n"), old
        path.write_bytes(original.replace(b"\r\n", b"\n").replace(old, new, 1))
        try:
            r.check_compose()
            raise AssertionError(f"accepted {new}")
        except r.Stop as e:
            print("refused:", str(e)[:150])
finally:
    path.write_bytes(original)
print("all checks passed")
