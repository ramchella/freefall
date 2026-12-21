"""Build the per-item review ledger from triage, clusters, lane fix/review results and the claim audit.

usage: python3 -I build_ledger.py <review/upstream dir> <repo worktree> <integration branch>
"""
import csv, glob, json, os, re, subprocess, sys

W, REPO, BRANCH = sys.argv[1], sys.argv[2], sys.argv[3]
L = lambda p: json.load(open(p))
ix = {x["id"]: x for x in L(f"{W}/index.json")}
rows = L(f"{W}/work/triage_all.json")
clusters = L(f"{W}/work/clusters.json")
cl_of = {m: c for c in clusters for m in c["members"]}

# Final commit shas on the integration branch, keyed by subject (shas change when lanes are cherry-picked).
log = subprocess.run(["git", "-C", REPO, "log", "--format=%H\x1f%s", f"upstream/main..{BRANCH}"],
                     capture_output=True, text=True).stdout
final_by_subject = {}
for line in log.splitlines():
    h, s = line.split("\x1f", 1)
    final_by_subject.setdefault(s, h)

def subject_of(sha):
    r = subprocess.run(["git", "-C", REPO, "log", "-1", "--format=%s", sha], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None

def final_sha(sha):
    """The integration-branch commit(s) for a fix: a field may list several."""
    found = []
    for one in re.split(r"[,\s;]+", sha or ""):
        s = subject_of(one) if one else None
        h = final_by_subject.get(s, "") if s else ""
        if h and h not in found:
            found.append(h)
    return " ".join(found)

TRIAGE_MAP = {
    "present-in-local-main": "already-fixed-locally",
    "not-applicable-to-fork": "inapplicable-to-fork",
}

def triage_disposition(r):
    cat = r["category"]
    if cat == "junk-spam":
        return "not-actionable", "Junk/spam or empty item: " + r["finding"]
    if cat == "question-support":
        return "not-actionable", "Question or support request, not a code defect: " + r["finding"]
    if r["finding_valid"] == "likely-invalid":
        return "invalid-finding", r["evidence"]
    if r["local_status"] in TRIAGE_MAP:
        return TRIAGE_MAP[r["local_status"]], r["evidence"]
    if cat in ("feature", "docs", "refactor") or r["finding_valid"] == "n/a-feature":
        return "feature-or-intentional", "Product decision needed: " + r["finding"]
    return "unconfirmed", r["evidence"]

ledger = {}
for iid, r in rows.items():
    d, ev = triage_disposition(r)
    ledger[iid] = {"source": "triage", "disposition": d, "evidence": ev, "finding_valid": r["finding_valid"],
                   "fix_commit": "", "tests": ""}

# Claim audit overrides triage for audited items.
for f in sorted(glob.glob(f"{W}/work/audit/out-*.json")):
    for it in L(f)["items"]:
        ledger[it["id"]].update(source="audit", disposition=it["disposition"], evidence=it["evidence"],
                                finding_valid=it["finding_valid"], audit_verdict=it["verdict"])

# Lane fix results, then reviewer updates.
commit_info = {}
for f in sorted(glob.glob(f"{W}/work/results/*/*.fix.json")):
    data = L(f)
    for c in data.get("commits", []):
        commit_info[c["sha"]] = c
    for it in data["items"]:
        if it["id"] not in ledger:
            ledger[it["id"]] = {"source": "verify", "disposition": "", "evidence": "", "finding_valid": "", "fix_commit": "", "tests": ""}
        ledger[it["id"]].update(source="verify", disposition=it["disposition"], evidence=it["evidence"],
                                finding_valid=it["finding_valid"], fix_commit=it.get("fix_commit", ""))
for f in sorted(glob.glob(f"{W}/work/results/*/batch-*.review.json")):
    data = L(f)
    remap = {v["original_sha"]: v for v in data.get("verdicts", [])}
    for iid, e in ledger.items():
        v = remap.get(e.get("fix_commit"))
        if v:
            e["review"] = f'{v["decision"]}: {v["reason"]}'
            e["fix_commit"] = v["final_sha"] if v["decision"] != "reject" else ""
    for u in data.get("item_updates", []):
        if u["id"] in ledger:
            ledger[u["id"]].update(source="review", disposition=u["disposition"], evidence=u["evidence"],
                                   fix_commit=u.get("fix_commit", ""))

# Manual overrides recorded by the lead reviewer (integration-time decisions).
ov = f"{W}/work/overrides.json"
if os.path.exists(ov):
    for iid, u in L(ov).items():
        ledger[iid].update(u, source="lead")

NEW = L(f"{W}/work/new_items.json") if os.path.exists(f"{W}/work/new_items.json") else {}
for iid, meta in NEW.items():
    ix.setdefault(iid, meta)
    rows.setdefault(iid, {"category": "untriaged", "severity": "unknown", "platform": "unknown", "upstream_outcome": meta["status"]})
    cl_of.setdefault(iid, {"cid": "N", "title": "filed after snapshot", "members": [iid]})
    ledger.setdefault(iid, {"source": "none", "disposition": "unconfirmed", "evidence": "not reviewed", "finding_valid": "", "fix_commit": "", "tests": ""})
out = []
for iid in sorted(ledger, key=lambda i: (i.split("-")[0], int(i.split("-")[1]))):
    e, x, r, c = ledger[iid], ix[iid], rows[iid], cl_of[iid]
    fsha = final_sha(e["fix_commit"]) if e["fix_commit"] else ""
    if e["disposition"] == "confirmed-fixed" and not fsha:
        e["evidence"] = "[fix commit not on integration branch] " + e["evidence"]
        e["disposition"] = "confirmed-unfixed"
    ci = commit_info.get(e["fix_commit"], {})
    out.append({
        "id": iid, "url": x["url"], "kind": x["kind"], "github_state": x["status"], "title": x["title"],
        "cluster": c["cid"], "cluster_title": c["title"], "cluster_members": " ".join(c["members"]),
        "category": r["category"], "severity": r["severity"], "platform": r["platform"],
        "finding_valid": e["finding_valid"], "disposition": e["disposition"], "evidence": e["evidence"],
        "fix_commit": fsha, "tests": ci.get("tests_run", ""), "pending": ci.get("pending_verification", ""),
        "review": e.get("review", ""), "decided_by": e["source"], "upstream_outcome": r["upstream_outcome"],
    })

with open(f"{W}/ledger.jsonl", "w") as f:
    for o in out:
        f.write(json.dumps(o) + "\n")
with open(f"{W}/ledger.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
    w.writeheader()
    w.writerows(out)
from collections import Counter
print(len(out), Counter(o["disposition"] for o in out))
