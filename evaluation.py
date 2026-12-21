"""Pair expected and predicted issues without provider or UI dependencies."""

def pair(expected: list, predicted: list) -> list:
    """Pair each expected item with one predicted item: same equipment_id first, else keyword in mention/quote."""
    used, pairs = set(), []
    for e in expected:
        hit = None
        for i, p in enumerate(predicted):
            if i not in used and e["equipment_id"] != "unknown" and p["equipment_id"] == e["equipment_id"]:
                hit = i; break
        if hit is None:
            for i, p in enumerate(predicted):
                text = (p.get("equipment_mention", "") + " " + p.get("source_quote", "")).lower()
                if i not in used and e["match"].lower() in text:
                    hit = i; break
        if hit is not None:
            used.add(hit)
        pairs.append((e, predicted[hit] if hit is not None else None))
    return pairs


