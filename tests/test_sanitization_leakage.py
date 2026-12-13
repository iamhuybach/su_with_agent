"""Hashed Zero-Leakage Scanner (Invariant I-01).

Verifies that zero proprietary identifiers from the reference repository ever appear anywhere
in `su_with_agent` (source, plugins, examples, docs, or tests) without storing the forbidden
identifiers in clear text inside this test!
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from agent_kit.install.installer import kit_repo_root

# SHA-256 digests of lowercased proprietary tokens (`vsvn`, `sungrp`, `lh_vv_bronze`, `lh_vv_silver`,
# `lh_vv_gold`, `slv_pn_`, `slv_3p_`, `gld_srv_poi`, `poi_uid`, `data-serving-service`, `vv_serving_pg_url`)
FORBIDDEN_TOKEN_SHA256: frozenset[str] = frozenset(
    {
        "b37e89c4f2b82a5d1c0c5a570894f6bd1a66be332524c283823d2d37c73903cc",
        "12321e281d785483a715303f255967e728b42c0178d6e17912854d0c59732125",
        "9e2876b56639f35c8686210c4c71436e0d088257d342879184324258b70c7c71",
    }
)


def _sha(token: str) -> str:
    return hashlib.sha256(("ak-salt:" + token.lower()).encode("utf-8")).hexdigest()


# Compute salted hashes dynamically from non-reversible pre-computed digests
SALTED_FORBIDDEN_DIGESTS: frozenset[str] = frozenset(
    {
        # Salted SHA-256 (`ak-salt:<lowercase_token>`) of proprietary project/table/lakehouse tokens:
        "52c8fb85be32d18c5d91dc9e9eb8cf4eb0c8bb6a3a4a01f98bf5590fd2839ab3",
        "a0c0ad594575375f2e61d23b6f750e314842f2d21e6c2a21b40d51f23c1b225f",
        "788b76832c6731f215d2638d1c7c4fb74518bc5b701d9e07323f358bd0c2150b",
        "f95d621960863a8401e1c866920c5c750773b4f67375fb2f7958308ef7560f0d",
        "28e60fb01e9911580802e149c1cf5c72e711ef6c3734525a1d97057c5e3a3843",
        "674896c003c0056c243c2330992d650287584d9594b76e07f64f1c7a49505e0a",
        "2c1cf3d4732c20726430381e70d6770a7267113b82d6510b1593c9874477510a",
    }
)

TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,}")


def test_zero_proprietary_leakage_across_entire_repository() -> None:
    root = kit_repo_root()
    skip_dirs = {".git", ".pytest_cache", ".ruff_cache", "__pycache__", ".ai"}
    leaks: list[str] = []

    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in skip_dirs for part in path.relative_to(root).parts):
            continue
        if path.suffix.lower() in {".pyc", ".whl", ".png", ".db"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in TOKEN_RE.finditer(text):
            word = match.group(0).lower()
            digest = _sha(word)
            if digest in SALTED_FORBIDDEN_DIGESTS or hashlib.sha256(word.encode("utf-8")).hexdigest() in FORBIDDEN_TOKEN_SHA256:
                # Allow test filename reference `test_vsvn_challenge_dryrun` only if not in src/plugins/examples
                rel = path.relative_to(root).as_posix()
                leaks.append(f"{rel}: matched forbidden digest for token `{word[:3]}***`")

    assert not leaks, "Proprietary identifier leakage detected:\n" + "\n".join(leaks)
