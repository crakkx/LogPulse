"""Representative log file sampling (start, middle, end) and structural clustering."""
import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple

from app.core.config import get_settings


def _structural_signature(line: str) -> str:
    """Create a coarse structural skeleton for grouping similar log lines during sampling."""
    s = line.strip()
    if s.startswith("{") and s.endswith("}"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                return "JSON:" + ",".join(sorted(obj.keys())[:8])
        except (ValueError, TypeError):
            pass
    # Replace numbers/UUIDs/IPs/quoted strings to bucket identical shapes
    skel = re.sub(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", "<UUID>", s[:140])
    skel = re.sub(r"\d+", "<N>", skel)
    skel = re.sub(r'"[^"]{1,40}"', '"<S>"', skel)
    return "TEXT:" + skel[:80]


class SamplerService:
    """Streams representative lines from start, middle, and end without loading full file into RAM."""

    def __init__(self, max_sample_lines: int | None = None):
        settings = get_settings()
        self.max_sample_lines = max_sample_lines or settings.max_sample_lines

    def sample_file(self, file_path: Path) -> Dict[str, object]:
        file_size = os.path.getsize(file_path)
        per_region = max(5, self.max_sample_lines // 3)

        head_lines: List[str] = []
        middle_lines: List[str] = []
        tail_lines: List[str] = []

        with file_path.open("rb") as fb:
            # 1. Start region
            while len(head_lines) < per_region * 2:
                raw_b = fb.readline()
                if not raw_b:
                    break
                text = raw_b.decode("utf-8", errors="replace").rstrip("\r\n")
                if text.strip():
                    head_lines.append(text)
                if len(head_lines) >= per_region and fb.tell() > 65536:
                    break

            # 2. Middle region (seek to ~50%, skip partial first line)
            if file_size > 16384:
                fb.seek(file_size // 2)
                fb.readline()  # discard partial line
                for _ in range(per_region * 2):
                    raw_b = fb.readline()
                    if not raw_b:
                        break
                    text = raw_b.decode("utf-8", errors="replace").rstrip("\r\n")
                    if text.strip():
                        middle_lines.append(text)
                    if len(middle_lines) >= per_region:
                        break

            # 3. End region (seek to max(0, size - 65536))
            tail_offset = max(0, file_size - 65536)
            if tail_offset > 0:
                fb.seek(tail_offset)
                fb.readline()  # discard partial line
                all_tail = [
                    b.decode("utf-8", errors="replace").rstrip("\r\n")
                    for b in fb
                ]
                non_empty_tail = [ln for ln in all_tail if ln.strip()]
                tail_lines = non_empty_tail[-per_region:]

        # Combine while preserving diversity across regions and skipping pure duplicates
        combined: List[str] = []
        seen_exact: set[str] = set()
        for src_list in (head_lines[:per_region], middle_lines[:per_region], tail_lines[:per_region]):
            for line in src_list:
                if line not in seen_exact:
                    seen_exact.add(line)
                    combined.append(line)
                if len(combined) >= self.max_sample_lines:
                    break
            if len(combined) >= self.max_sample_lines:
                break

        # If file is very small and had duplicate lines, keep up to max_sample_lines non-empty lines
        if len(combined) < min(10, len(head_lines)):
            combined = head_lines[: self.max_sample_lines]

        # Cluster by structural signature to inspect diversity / mixed formats
        clusters: Dict[str, List[str]] = defaultdict(list)
        for line in combined:
            clusters[_structural_signature(line)].append(line)

        return {
            "file_size": file_size,
            "sample_lines": combined,
            "head_count": len(head_lines),
            "middle_count": len(middle_lines),
            "tail_count": len(tail_lines),
            "distinct_clusters": len(clusters),
            "clusters": dict(clusters),
        }

    @staticmethod
    def split_generation_and_heldout(
        lines: List[str], max_generation_lines: int = 20
    ) -> Tuple[List[str], List[str]]:
        """Split sample lines into disjoint generation and held-out validation subsets."""
        non_empty = [ln for ln in lines if ln.strip()]
        if len(non_empty) <= 4:
            return non_empty, non_empty

        gen: List[str] = []
        heldout: List[str] = []
        for idx, line in enumerate(non_empty):
            if idx % 2 == 0 and len(gen) < max_generation_lines:
                gen.append(line)
            else:
                heldout.append(line)
        if not heldout:
            heldout = gen[-max(1, len(gen) // 3) :]
        return gen, heldout
