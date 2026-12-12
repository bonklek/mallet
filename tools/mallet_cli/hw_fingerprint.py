"""Zero-dependency hardware & runtime fingerprinting for reproducible benchmark comparisons."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any

_ARCH_ALIASES: dict[str, str] = {
    "amd64": "x86_64",
    "x64": "x86_64",
    "aarch64": "arm64",
}

_HARD_FIELDS = ("os", "arch", "python_major_minor", "cpu_count")
_SOFT_FIELDS = ("cpu_model", "python_patch")


def _normalize_arch(raw: str) -> str:
    cleaned = raw.strip().lower()
    if not cleaned:
        return "unknown"
    return _ARCH_ALIASES.get(cleaned, cleaned)


def _normalize_cpu_model(raw: str | None) -> str:
    if not raw:
        return "unknown"
    collapsed = " ".join(raw.strip().split())
    return collapsed or "unknown"


def _detect_cpu_model(os_name: str) -> str:
    """Best-effort CPU model detection using stdlib/sysctl/procinfo without failing in sandboxes."""
    if os_name == "darwin":
        try:
            proc = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return _normalize_cpu_model(proc.stdout)
        except (OSError, subprocess.SubprocessError):
            pass
    elif os_name == "linux":
        try:
            cpuinfo = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
            for line in cpuinfo.splitlines():
                lower = line.lower()
                if lower.startswith(("model name", "hardware", "processor")):
                    if ":" in line:
                        val = line.split(":", 1)[1].strip()
                        if val and not val.isdigit():
                            return _normalize_cpu_model(val)
        except OSError:
            pass

    try:
        proc_str = platform.processor()
    except OSError:
        proc_str = ""
    return _normalize_cpu_model(proc_str)


def _split_python_version(version_str: str) -> tuple[str, str]:
    parts = [p.strip() for p in version_str.split(".") if p.strip()]
    if len(parts) >= 2:
        major_minor = f"{parts[0]}.{parts[1]}"
        patch = parts[2] if len(parts) >= 3 else "0"
        return major_minor, patch
    return version_str.strip() or "unknown", "0"


def _compute_fingerprint_sha256(core: dict[str, Any]) -> str:
    canonical = json.dumps(core, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def collect_hw_fingerprint() -> dict[str, Any]:
    """Collect a privacy-safe hardware & Python runtime fingerprint (no hostnames, users, or paths)."""
    os_name = (platform.system() or "unknown").strip().lower()
    arch = _normalize_arch(platform.machine() or "")
    cpu_count = os.cpu_count()
    py_version = platform.python_version()
    py_major_minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    py_patch = str(sys.version_info.micro)
    py_impl = (platform.python_implementation() or "unknown").strip().lower()
    cpu_model = _detect_cpu_model(os_name)

    core = {
        "os": os_name,
        "arch": arch,
        "cpu_count": cpu_count,
        "cpu_model": cpu_model,
        "python_major_minor": py_major_minor,
        "python_implementation": py_impl,
    }
    return {
        "os": os_name,
        "arch": arch,
        "cpu_count": cpu_count,
        "cpu_model": cpu_model,
        "python_version": py_version,
        "python_major_minor": py_major_minor,
        "python_patch": py_patch,
        "python_implementation": py_impl,
        "fingerprint_sha256": _compute_fingerprint_sha256(core),
    }


def _extract_field(fp: dict[str, Any], field: str) -> Any:
    if field in fp and fp[field] is not None:
        return fp[field]
    if field in ("python_major_minor", "python_patch") and isinstance(fp.get("python_version"), str):
        mm, patch = _split_python_version(fp["python_version"])
        return mm if field == "python_major_minor" else patch
    return fp.get(field)


def compare_hw_fingerprints(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
) -> dict[str, Any]:
    """Compare baseline and candidate fingerprints, separating hard mismatches from soft drift."""
    diffs: list[dict[str, Any]] = []

    for field in _HARD_FIELDS:
        b_val = _extract_field(baseline, field)
        c_val = _extract_field(candidate, field)
        if b_val != c_val:
            diffs.append(
                {
                    "field": field,
                    "severity": "mismatch",
                    "baseline": b_val,
                    "candidate": c_val,
                }
            )

    for field in _SOFT_FIELDS:
        b_val = _extract_field(baseline, field)
        c_val = _extract_field(candidate, field)
        if field == "cpu_model":
            b_val = _normalize_cpu_model(str(b_val) if b_val is not None else None)
            c_val = _normalize_cpu_model(str(c_val) if c_val is not None else None)
        if b_val != c_val:
            diffs.append(
                {
                    "field": field,
                    "severity": "warn",
                    "baseline": b_val,
                    "candidate": c_val,
                }
            )

    has_mismatch = any(d["severity"] == "mismatch" for d in diffs)
    has_warn = any(d["severity"] == "warn" for d in diffs)
    if has_mismatch:
        compatible = False
        severity = "mismatch"
    elif has_warn:
        compatible = True
        severity = "warn"
    else:
        compatible = True
        severity = "none"

    return {
        "compatible": compatible,
        "severity": severity,
        "diffs": diffs,
        "baseline_sha256": baseline.get("fingerprint_sha256"),
        "candidate_sha256": candidate.get("fingerprint_sha256"),
    }
