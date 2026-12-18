"""S00-AC-11: supply-chain scan of uv.lock (SEC-DEP)."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _lock() -> list[dict[str, object]]:
    data = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    return list(data["package"])


def _by_name() -> dict[str, dict[str, object]]:
    return {str(p["name"]): p for p in _lock()}


def test_s00_ac11_litellm_pinned_not_malicious() -> None:
    packages = _by_name()
    assert packages["litellm"]["version"] == "1.114.0"
    assert not [
        p for p in _lock() if p["name"] == "litellm" and p["version"] in ("1.82.7", "1.82.8")
    ]


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split(".")[:3])


def test_s00_ac11_checkpoint_cve_fixed() -> None:
    version = str(_by_name()["langgraph-checkpoint"]["version"])
    assert _version_tuple(version) >= (4, 4, 1)


def test_s00_ac11_forbidden_packages_absent() -> None:
    packages = _by_name()
    for forbidden in ("langchain-mcp-adapters", "fastmcp", "alembic", "pandas"):
        assert forbidden not in packages
    mcp_version = _version_tuple(str(packages["mcp"]["version"]))
    assert (2, 3, 0) <= mcp_version < (3, 0, 0)
    assert packages["httpx2"]["version"] == "2.18.1"
    assert packages["httpcore2"]["version"] == "2.18.1"


def test_s00_ac11_every_package_hashed() -> None:
    missing: list[str] = []
    for package in _lock():
        source = package.get("source")
        if not isinstance(source, dict) or "registry" not in source:
            continue
        artifacts = list(package.get("wheels", [])) + (
            [package["sdist"]] if "sdist" in package else []
        )
        if not artifacts or not all(
            str(a.get("hash", "")).startswith("sha256:") for a in artifacts
        ):
            missing.append(str(package["name"]))
    assert missing == []


def test_s00_ac11_httpx2_provenance() -> None:
    packages = _by_name()
    mcp_dependencies = {d["name"] for d in packages["mcp"]["dependencies"]}  # type: ignore[attr-defined]
    assert "httpx2" in mcp_dependencies
    for name in ("httpx2", "httpcore2"):
        source = packages[name]["source"]
        assert source == {"registry": "https://pypi.org/simple"}
