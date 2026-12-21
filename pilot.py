"""Aggregate anonymized matched pilot sessions. No network or database access."""
import csv
import math
from statistics import median, mean
import sys
import json


def summarize(rows):
    pairs = {}
    for row in rows:
        key, mode = row["pair"].strip(), row["mode"]
        if not key or mode not in ("manual","assisted") or mode in pairs.setdefault(key,{}):
            raise ValueError("Each pair needs one manual and one assisted session")
        d = {k:float(v) for k,v in row.items() if k not in ("pair","mode")}
        if any(not math.isfinite(v) or v<0 for v in d.values()):
            raise ValueError("Use finite nonnegative values")
        if not 1<=d["rating"]<=5 or d["review_s"]>d["total_s"] or not d["total_s"]:
            raise ValueError("Check rating and duration")
        if d["omitted"]>d["required"] or d["traceable"]>d["claims"]:
            raise ValueError("Invalid denominator")
        if any(not d[k].is_integer() for k in ("rating","omitted","required","traceable","claims")):
            raise ValueError("Counts and ratings must be integers")
        pairs[key][mode]=d
    if not pairs or any(len(v)!=2 for v in pairs.values()):
        raise ValueError("Supply complete pairs before calculating outcomes")
    result = {"pairs":len(pairs),"median_seconds_saved":median(
        p["manual"]["total_s"]-p["assisted"]["total_s"] for p in pairs.values())}
    for mode in ("manual","assisted"):
        group = [p[mode] for p in pairs.values()]
        def rate(k,n):
            den = sum(r[n] for r in group)
            return round(100*sum(r[k] for r in group)/den,2) if den else None
        result[mode] = dict(total_median_s=median(r["total_s"] for r in group),
                            review_median_s=median(r["review_s"] for r in group),
                            omission_pct=rate("omitted","required"),traceability_pct=rate("traceable","claims"),
                            mean_cost_usd=mean(r["cost_usd"] for r in group),
                            mean_rating=mean(r["rating"] for r in group))
    return result


if __name__=="__main__":
    with open(sys.argv[1],encoding="utf-8-sig",newline="") as file:
        print(json.dumps(summarize(csv.DictReader(file)),indent=2))

