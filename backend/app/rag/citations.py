"""Keep only the sources an answer actually cites.

Retrieval always returns the top-k passages, even for a question the documents
have nothing to do with ("what's 15% of 240?"). The model is told to cite what it
uses as [1], [2][3] or [1, 2], so after the answer is finished we keep just those.
"""

import re
from typing import Any

# A bracket holding citation numbers: [2], [1, 3], [2-4], [1–3; 5]
_CITATION = re.compile(r"\[(\d+(?:\s*(?:[,;]|[-–])\s*\d+)*)\]")
_RANGE = re.compile(r"(\d+)\s*[-–]\s*(\d+)")
_MAX_RANGE = 50  # ignore absurd ranges like [1-100000]


def cited_indexes(text: str) -> set[int]:
    indexes: set[int] = set()
    for group in _CITATION.findall(text):
        for part in re.split(r"[,;]", group):
            if match := _RANGE.fullmatch(part.strip()):
                start, end = int(match[1]), int(match[2])
                if start <= end and end - start <= _MAX_RANGE:
                    indexes.update(range(start, end + 1))
            elif part.strip().isdigit():
                indexes.add(int(part))
    return indexes


def keep_cited(text: str, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The sources whose [index] appears in the answer (numbers stay as they were)."""
    cited = cited_indexes(text)
    return [source for source in sources if source.get("index") in cited]
