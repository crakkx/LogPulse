"""State reducers for parallel LangGraph specialist branches."""
from typing import Any, Dict, List


def merge_list_dedup(existing: List[Any] | None, new: List[Any] | None) -> List[Any]:
    out = list(existing or [])
    for item in new or []:
        if item not in out:
            out.append(item)
    return out


def append_list(existing: List[Any] | None, new: List[Any] | None) -> List[Any]:
    out = list(existing or [])
    if new:
        out.extend(new)
    return out


def merge_dicts(existing: Dict[str, Any] | None, new: Dict[str, Any] | None) -> Dict[str, Any]:
    out = dict(existing or {})
    if new:
        out.update(new)
    return out


def sum_ints(existing: int | None, new: int | None) -> int:
    return (existing or 0) + (new or 0)


def merge_findings(existing: List[Dict[str, Any]] | None, new: List[Dict[str, Any]] | None) -> List[Dict[str, Any]]:
    """Merge specialist findings by semantic key so reinvestigation updates in-place without duplicating."""
    out = list(existing or [])
    index_by_key: Dict[str, int] = {}
    for idx, item in enumerate(out):
        key = f"{item.get('detector', '')}|{item.get('service', '')}|{item.get('window_start', '')}|{item.get('event_id', '')}|{item.get('metric', '')}"
        index_by_key[key] = idx
    for item in new or []:
        key = f"{item.get('detector', '')}|{item.get('service', '')}|{item.get('window_start', '')}|{item.get('event_id', '')}|{item.get('metric', '')}"
        if key in index_by_key:
            out[index_by_key[key]] = item
        else:
            index_by_key[key] = len(out)
            out.append(item)
    return out
