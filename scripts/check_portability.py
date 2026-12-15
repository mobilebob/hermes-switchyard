#!/usr/bin/env python3
"""Check tracked repository files for portable, public-ready content."""
from __future__ import annotations

import argparse
import hashlib
import io
import ipaddress
import json
import re
import subprocess
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SELF_RELATIVE = Path(__file__).resolve().relative_to(ROOT).as_posix()
TEXT_SUFFIXES = {
    ".json",
    ".md",
    ".py",
    ".sh",
    ".toml",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
ABSOLUTE_PATH = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/]|/(?:home|Users|private|var|tmp)(?:/|\\\\))")
IPV4 = re.compile(r"(?<![0-9])(?:\d{1,3}\.){3}\d{1,3}(?![0-9])")
PRIVATE_HOSTNAME = re.compile(
    r"(?i)(?<![A-Za-z0-9_.-])(?:[A-Za-z0-9-]+\.)+(?:local|lan|internal|home|corp)(?![A-Za-z0-9_.(-])"
)
CREDENTIAL_ASSIGNMENT = re.compile(
    r"(?ix)(?:\b|_)(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|passwd|private[_-]?key|secret)\b"
    r"\s*[:=]\s*(?:[\"'](?P<quoted>[^\"'\r\n]{8,})[\"']|(?P<bare>[A-Za-z0-9][A-Za-z0-9_./+=:-]{11,}))"
)
TOKEN_SHAPE = re.compile(
    r"(?i)\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}|"
    r"xox[baprs]-[A-Za-z0-9-]{16,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,})\b"
)
STALE_BRANDING = re.compile(r"(?i)\bopenclaw\b")
AGENT_IDENTITY = re.compile(r"(?im)^\s*(?:author|authors|committer|signer)\s*:\s*(?:hermes|gpt|claude|codex|assistant)\b")
NON_ENGLISH_COMMENT_SCRIPT = re.compile(
    r"[\u0370-\u052f\u0590-\u08ff\u0900-\u0dff\u1100-\u11ff\u3040-\u30ff\u3130-\u318f\u4e00-\u9fff]"
)
TRACKED_OPERATIONAL_NAME = re.compile(
    r"(?i)(?:^|[-_.])(handoff|hand-off|transcript|session-log|evidence)(?:[-_.]|$)"
)
SYNTHETIC_CREDENTIAL_VALUES = frozenset(
    {
        "test-key",
        "fixture-key",
        "fixture-key-value",
        "fixture-key",
        "fixture-profile-a",
        "fixture-profile-b",
        "offline-only-placeholder",
        "not-a-release-value",
    }
)
# These exact public historical blobs contain a redaction-test alphabet token
# and a benchmark's synthetic /tmp/ path. Exempt only their known findings in
# history, never the live tree, other blob bytes, or additional finding types.
KNOWN_BENIGN_HISTORY = {
    ("tests/test_session_search_rerank.py", "5bb8de4dbfb1d66cf6d069434b9075da12b0845fe4dff32af075e2b1126a5358"): frozenset({
        "credential-shaped token in tests/test_session_search_rerank.py",
        "credential-shaped assignment in tests/test_session_search_rerank.py",
    }),
    ("docs/benchmarks/feature-battery-c8e6008.json", "3b76ca9f7e4ee91030d61adc0a8fd049149a2b1d258687dd7a8972528eeaac61"): frozenset({
        "host-specific absolute path in docs/benchmarks/feature-battery-c8e6008.json",
    }),
    # Historical test-only transport keys and browser-diagnostic path fixtures.
    # These exemptions match the exact blob and finding; current files and any
    # new historical bytes remain subject to the full scanner.
    ("tests/test_two_stage_routing.py", "7cc4c0fb4a27ab6b77139ef5b3b7496cc42dbe42fd68fd9ee68b6ed9c7fd3b6c"): frozenset({
        "credential-shaped assignment in tests/test_two_stage_routing.py",
    }),
    ("tests/test_two_stage_wiring.py", "f942f86240ba81d9667d5635eb2d9dab2f1169df61f7c7755ec6c22f08bcb6b0"): frozenset({
        "credential-shaped assignment in tests/test_two_stage_wiring.py",
    }),
    ("tests/test_browser_startup.py", "f99dccedcb54c70ec8b01e783c97d12d7261b2af33dfaf9604308ebaed1dfb1e"): frozenset({
        "host-specific absolute path in tests/test_browser_startup.py",
    }),
    # Offline effort-evaluation client key "offline-eval" (example.invalid
    # endpoints). Replaced by the synthetic fixture key in the next commit.
    ("evaluation/adaptive_effort_eval.py", "5b74119bae48fb97b8a3fd130d171a7b741449a19649794560d1c3a6d157f517"): frozenset({
        "credential-shaped assignment in evaluation/adaptive_effort_eval.py",
    }),
    # Synthetic client keys in tests using an injected lambda.
    ("tests/test_typesafe_model_resolution.py", "f973025a2d866545cc1d39c03200220820526fb5c0016771a8645aeb0bdd9b84"): frozenset({
        "credential-shaped assignment in tests/test_typesafe_model_resolution.py",
    }),
    ("tests/test_typesafe_model_resolution.py", "f4f52a6ce99f160dc08ca54cdc2ad77020932b66784e7adfdc6c8df1311391e9"): frozenset({
        "credential-shaped assignment in tests/test_typesafe_model_resolution.py",
    }),
    # Documentation uses a variable reference, not a key.
    ("docs/WEB-SCREENING-PROTOTYPE.md", "151153bd3f282ec7cc6fa425771b1b5f0607c57e2fbcc3098c888b3b09902eae"): frozenset({
        "credential-shaped assignment in docs/WEB-SCREENING-PROTOTYPE.md",
    }),
    ("docs/WEB-SCREENING-PROTOTYPE.md", "e80584652b3846ea3072782bde416e7dc9a070473a7d2dff762662e8beda1fa5"): frozenset({
        "credential-shaped assignment in docs/WEB-SCREENING-PROTOTYPE.md",
    }),
    # Sentinel for the parent-owned transport, not a credential.
    ("evaluation/jev_skills_comparison/live_worker.py", "b6a2d7c86fd31a3c793439d6f83962ed448ae897cb7d4d0c6c807d3127c0adde"): frozenset({
        "credential-shaped assignment in evaluation/jev_skills_comparison/live_worker.py",
    }),
    ("evaluation/jev_skills_comparison/live_worker.py", "344f0978b00f7f8e4c8a57c681977a595db496a824a0035bcd4450302315cac8"): frozenset({
        "credential-shaped assignment in evaluation/jev_skills_comparison/live_worker.py",
    }),
    # Offline transport fixtures.
    ("tests/test_jev_combined_lifecycle_offline.py", "19db4e5f867ec5da067256f2ca499fce19569c6cc72f02abc3666f40e83d3a87"): frozenset({
        "credential-shaped assignment in tests/test_jev_combined_lifecycle_offline.py",
    }),
    ("tests/test_jev_combined_lifecycle_offline.py", "4b499a5f308ef9d0a4b20a3524c16e2de76490130fcfccce6c7760444a22e182"): frozenset({
        "credential-shaped assignment in tests/test_jev_combined_lifecycle_offline.py",
    }),
    # Mock object and dictionary references.
    ("tests/test_shared_jev_identity.py", "e8163cb2345fd9322e73dd0bcc35ad9aa3c82f7477bb9e1906c03e949263638c"): frozenset({
        "credential-shaped assignment in tests/test_shared_jev_identity.py",
    }),
    # Test transport placeholder.
    ("tests/test_shared_jev_runtime.py", "d94ca8cfd9655aa13d2b06aa541e717e6468804e026065de8559d52c0cff5609"): frozenset({
        "credential-shaped assignment in tests/test_shared_jev_runtime.py",
    }),
    # Synthetic prototype client.
    ("tests/test_web_screening_prototype.py", "fd978d5993be68512b1946b26c909f2c10b8a1f38526eac21769f7e84f2e3114"): frozenset({
        "credential-shaped assignment in tests/test_web_screening_prototype.py",
    }),
    ("tests/test_web_screening_prototype.py", "b8958ca0d195f2b0090ebf81dbc2adde7cb3bf6c9b86212d7637a8d331855d90"): frozenset({
        "credential-shaped assignment in tests/test_web_screening_prototype.py",
    }),
    # Fixed mock installation path in an environment preservation test.
    ("tests/test_stage_a2_audit_launcher.py", "66506a1fbe51b68b66a9f3da3d8482ecc063f90c6286df90353107925765648d"): frozenset({
        "host-specific absolute path in tests/test_stage_a2_audit_launcher.py",
    }),
    # Attribute access on a passage object, not a hostname.
    ("hermes_switchyard/memory_screening.py", "5dc31b74f5e2f670f5afd9da329f7c48de4b89a032c245bb6d00d0541b6de0e5"): frozenset({
        "private hostname suffix in hermes_switchyard/memory_screening.py",
    }),
    # Timestamp pattern; digit tokens around a colon resemble a drive.
    ("hermes_switchyard/runtime_provenance.py", "7ec625e1a79e992cfb2295f63c53ce0782530e8bb56621698c693a2355f12c3a"): frozenset({
        "host-specific absolute path in hermes_switchyard/runtime_provenance.py",
    }),
    # Same timestamp pattern in the ledger.
    ("hermes_switchyard/usage_ledger.py", "889af64b0e479afed6275891af61fbae88d83ec505dbc807a47e3e0e290cb8c7"): frozenset({
        "host-specific absolute path in hermes_switchyard/usage_ledger.py",
    }),
}
# This one historical source module implements a validator. It contains no
# billing records. Keep rejecting names like this in the working tree.
_BILLING_VALIDATOR = "evaluation/jev_skills_comparison/billing_evidence.py"
_VALIDATOR_DIGEST = "aaaea0f57cc1315d94cab272fb107d2d6da27360c0b546013d0d9b3ba707c7ca"
CREDENTIAL_FILE_NAMES = frozenset({
    ".env",
    ".credentials",
    "auth.json",
    "credentials",
    "credentials.json",
    "secret.json",
    "secrets.json",
})
CREDENTIAL_FILE_SUFFIXES = frozenset({".key", ".pem", ".p12", ".pfx"})
REQUIRED_MANIFEST_TEXT = (
    "name: hermes-switchyard",
    "author: bgrablin",
    "jev_computer_use",
    "jev_skill_select",
    "jev_skill_select_many",
    "jev_model_route",
    "jev_session_search_rerank",
)


def _yaml_scalar(text: str, key: str) -> str | None:
    match = re.search(rf"(?m)^\s*{re.escape(key)}:\s*([^#\r\n]+)", text)
    if match is None:
        return None
    value = match.group(1).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value or None


def _tracked_files(root: Path) -> list[Path]:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("git tracked-file listing failed") from exc
    if result.returncode != 0:
        raise RuntimeError("git tracked-file listing failed")
    paths: list[Path] = []
    for raw in result.stdout.split(b"\0"):
        if not raw:
            continue
        relative = raw.decode("utf-8", errors="strict")
        path = root / relative
        if path.is_file():
            paths.append(path)
        else:
            raise RuntimeError(f"tracked file is missing: {relative}")
    return sorted(paths, key=lambda path: path.relative_to(root).as_posix())


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _tracked_path_failures(relative: str) -> list[str]:
    path = Path(relative)
    lower_name = path.name.casefold()
    failures: list[str] = []
    if path.suffix.casefold() in {".log", ".jsonl"}:
        failures.append(f"operational log file is tracked in {relative}")
    if any(part.casefold() in {"evidence", "local-evidence", "raw-runs", "handoffs"} for part in path.parts):
        failures.append(f"operational evidence path is tracked in {relative}")
    if TRACKED_OPERATIONAL_NAME.search(lower_name):
        failures.append(f"operational handoff or transcript name is tracked in {relative}")
    return failures


def _comment_failures(relative: str, text: str) -> list[str]:
    if not relative.casefold().endswith(".py"):
        return []
    failures: list[str] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        for token in tokens:
            if token.type == tokenize.COMMENT and NON_ENGLISH_COMMENT_SCRIPT.search(token.string):
                failures.append(f"non-English script in Python comment in {relative}")
                break
    except (tokenize.TokenError, IndentationError):
        # Compilation is a separate check; keep the hygiene scan focused on
        # files that can be tokenized without exposing parser text.
        pass
    return failures


def _ipv4_is_allowed(relative: str, address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.version != 4:
        return False
    if ip.is_loopback:
        return True
    return relative.startswith("tests/")


def _has_disallowed_ipv4(relative: str, text: str) -> bool:
    return any(not _ipv4_is_allowed(relative, match.group(0)) for match in IPV4.finditer(text))


def _content_failures(relative: str, text: str) -> list[str]:
    failures: list[str] = []
    if ABSOLUTE_PATH.search(text):
        failures.append(f"host-specific absolute path in {relative}")
    if _has_disallowed_ipv4(relative, text):
        failures.append(f"IPv4 address in {relative}")
    if PRIVATE_HOSTNAME.search(text) and not relative.startswith("tests/"):
        failures.append(f"private hostname suffix in {relative}")
    if STALE_BRANDING.search(text):
        failures.append(f"stale branding in {relative}")
    if AGENT_IDENTITY.search(text):
        failures.append(f"agent identity attribution in {relative}")
    if TOKEN_SHAPE.search(text):
        failures.append(f"credential-shaped token in {relative}")
    for match in CREDENTIAL_ASSIGNMENT.finditer(text):
        value = (match.group("quoted") or match.group("bare") or "").casefold()
        if value not in SYNTHETIC_CREDENTIAL_VALUES:
            failures.append(f"credential-shaped assignment in {relative}")
            break
    failures.extend(_comment_failures(relative, text))
    return failures


def _credential_path_failures(relative: str) -> list[str]:
    name = Path(relative).name.casefold()
    if name in CREDENTIAL_FILE_NAMES or name.endswith(tuple(CREDENTIAL_FILE_SUFFIXES)):
        return [f"credential file is tracked in {relative}"]
    if name.startswith(".env.") and name != ".env.example":
        return [f"credential file is tracked in {relative}"]
    return []


def _text_from_bytes(data: bytes) -> str | None:
    """Return UTF-8 text, or None for binary content such as branding images."""
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _history_path_failures(relative: str, data: bytes) -> list[str]:
    findings = _tracked_path_failures(relative)
    if relative == _BILLING_VALIDATOR and hashlib.sha256(data).hexdigest() == _VALIDATOR_DIGEST:
        expected = f"operational handoff or transcript name is tracked in {relative}"
        return [failure for failure in findings if failure != expected]
    return findings


def _history_content_failures(relative: str, data: bytes) -> list[str]:
    text = _text_from_bytes(data)
    if text is None:
        return []
    digest = hashlib.sha256(data).hexdigest()
    allowed = KNOWN_BENIGN_HISTORY.get((relative, digest), frozenset())
    return [failure for failure in _content_failures(relative, text) if failure not in allowed]


def _manifest_failures(root: Path) -> list[str]:
    failures: list[str] = []
    manifest = root / "plugin.yaml"
    if not manifest.is_file():
        return ["missing root plugin.yaml"]
    text = manifest.read_text(encoding="utf-8", errors="replace")
    version = _yaml_scalar(text, "version")
    if version is None:
        failures.append("root manifest has no version")
    for required in REQUIRED_MANIFEST_TEXT:
        if required not in text:
            failures.append(f"root manifest missing {required!r}")

    readme = root / "README.md"
    if version is not None and readme.is_file():
        readme_text = readme.read_text(encoding="utf-8", errors="replace")
        readme_version = re.search(r"(?m)^Version:\s*([^\s]+)\s*$", readme_text)
        if readme_version is None or readme_version.group(1) != version:
            failures.append("README version does not match plugin.yaml")

    skill = root / "hermes_switchyard" / "skills" / "hermes-switchyard-operations" / "SKILL.md"
    if version is not None and skill.is_file():
        skill_version = _yaml_scalar(skill.read_text(encoding="utf-8", errors="replace"), "version")
        if skill_version != version:
            failures.append("skill version does not match plugin.yaml")
    return failures


def _fixture_failures(root: Path) -> list[str]:
    fixture = root / "evaluation" / "fixtures.json"
    if not fixture.is_file():
        return ["missing evaluation/fixtures.json"]
    try:
        book = json.loads(fixture.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ["evaluation fixtures are not valid JSON"]
    failures: list[str] = []
    if not isinstance(book, dict) or book.get("public_synthetic") is not True:
        failures.append("evaluation fixture book is not marked public_synthetic")
        return failures
    fixtures = book.get("fixtures")
    if not isinstance(fixtures, list) or not fixtures:
        failures.append("evaluation fixture book has no fixtures")
        return failures
    for index, item in enumerate(fixtures):
        if not isinstance(item, dict) or item.get("public_synthetic") is not True:
            failures.append(f"evaluation fixture {index} is not marked public_synthetic")
            continue
        expected = item.get("expected")
        if not isinstance(expected, dict):
            failures.append(f"evaluation fixture {index} has no expected result")
            continue
        network_expected = item.get("kind") == "skill" or expected.get("network") is True
        response_present = item.get("synthetic_response") is not None
        if network_expected != response_present:
            failures.append(f"evaluation fixture {index} network fixture boundary is inconsistent")
    return failures


def _history_commits(root: Path) -> list[str]:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "rev-list", "--all"],
            capture_output=True,
            check=False,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("git history listing failed") from exc
    if result.returncode != 0:
        raise RuntimeError("git history listing failed")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _history_failures(root: Path, text_suffixes: set[str]) -> list[str]:
    failures: list[str] = []
    # Content checks are pure functions of path and blob. Preserve the full
    # commit-by-commit report, including repeated findings.
    checked: dict[tuple[str, str], list[str]] = {}
    for commit in _history_commits(root):
        try:
            tree = subprocess.run(
                ["git", "-C", str(root), "ls-tree", "-r", "-z", commit],
                capture_output=True,
                check=False,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("git history tree listing failed") from exc
        if tree.returncode != 0:
            raise RuntimeError("git history tree listing failed")
        for entry in tree.stdout.split(b"\0"):
            if not entry:
                continue
            meta, tab, raw_relative = entry.partition(b"\t")
            if not tab or not raw_relative or not re.fullmatch(rb"[0-7]+ blob (?:[0-9a-f]{40}|[0-9a-f]{64})", meta):
                raise RuntimeError("git history contains an invalid or non-blob entry")
            oid = meta.rsplit(b" ", 1)[1].decode("ascii")
            try:
                relative = raw_relative.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise RuntimeError("git history tree contains a non-UTF-8 path") from exc
            if relative == SELF_RELATIVE:
                continue
            failures.extend(_credential_path_failures(relative))
            key = relative, oid
            if key in checked:
                failures.extend(f"history {commit[:12]}: {failure}" for failure in checked[key])
                continue
            try:
                shown = subprocess.run(
                    ["git", "-C", str(root), "cat-file", "blob", oid],
                    capture_output=True,
                    check=False,
                    timeout=30,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise RuntimeError("git history file read failed") from exc
            if shown.returncode != 0:
                raise RuntimeError(f"git history blob read failed: {relative}")
            checked[key] = _history_path_failures(relative, shown.stdout)
            checked[key].extend(_history_content_failures(relative, shown.stdout))
            for failure in checked[key]:
                failures.append(f"history {commit[:12]}: {failure}")
    return failures


def run_checks(root: Path, include_history: bool = False) -> list[str]:
    root = Path(root).resolve()
    failures = _manifest_failures(root)
    failures.extend(_fixture_failures(root))
    tracked = _tracked_files(root)
    for path in tracked:
        relative = _relative(root, path)
        failures.extend(_tracked_path_failures(relative))
        failures.extend(_credential_path_failures(relative))
        if relative != SELF_RELATIVE:
            text = _text_from_bytes(path.read_bytes())
        else:
            text = None
        if text is not None:
            failures.extend(_content_failures(relative, text))
    if include_history:
        failures.extend(_history_failures(root, TEXT_SUFFIXES))
    return failures


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    parser.add_argument("--history", action="store_true", help="scan committed history as well as the current tracked tree")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        failures = run_checks(args.root, include_history=args.history)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if failures:
        for failure in failures:
            print(f"ERROR: {failure}", file=sys.stderr)
        return 1
    print("portability and public-hygiene checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
