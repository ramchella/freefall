"""Write LEDGER.md (readable summary) from ledger.jsonl. usage: python3 -I ledger_md.py <review/upstream dir> <head sha>"""
import json, sys
from collections import Counter
W, HEAD = sys.argv[1], sys.argv[2]
L = [json.loads(l) for l in open(f"{W}/ledger.jsonl")]
HI = ["data-loss", "wrong-target-action", "failed-stop", "crash", "hang", "regression", "security"]
def link(r): return f"[{r['id']}]({r['url']})"
def cut(s, n=220): s = " ".join(str(s).split()); return s if len(s) <= n else s[: n - 1] + "…"
out = []
w = out.append
w("# Upstream review ledger: walidboulanouar/freefall → ramchella/freefall\n")
w("| | |\n|---|---|")
w("| Review started | 2026-12-21T11:24:42Z (inventory snapshot) |")
w("| Catch-up cut-off | 2026-12-21T13:45:38Z (10 items filed after the snapshot added: #2683–#2692) |")
w("| upstream/main | 67d375713405aab12cea4bc5eadab121d822af71 (unchanged during the review) |")
w("| fork main at start | ddef0673ca0b407a9de2141885a24be9506dba79 |")
w(f"| Result | branch codex/upstream-review, HEAD {HEAD} (contains the user's main) |\n")
pr = [r for r in L if r["kind"] == "pr"]; iss = [r for r in L if r["kind"] == "issue"]
w(f"**Inventory:** {len(pr)} PRs (all states: open, draft, closed, merged) and {len(iss)} open issues = {len(L)} items. "
  "At the snapshot GitHub reported 2,238 PRs and 398 open issues; all were retrieved (the issues endpoint's 1,853 PR rows were "
  "excluded). Items filed after 13:45Z, and new comments or pushes on existing items after they were read, are not covered.\n")
w("Full per-item data: `ledger.csv` / `ledger.jsonl` (link, cluster, category, severity, validity, disposition, evidence, "
  "fix commit, tests run, pending verification, reviewer verdict). Method and fork facts: `CONTEXT.md`.\n")
w("## Dispositions\n")
w("| Disposition | Items |\n|---|---|")
for d, n in Counter(r["disposition"] for r in L).most_common():
    w(f"| {d} | {n} |")
w("\n- **confirmed-fixed**: valid, present in the fork, fixed by the listed commit (with a test unless noted).")
w("- **confirmed-unfixed**: valid and present, not fixed; evidence says why (most are 'deferred: minor').")
w("- **already-fixed-locally**: valid, the fork already has the fix (file:line or commit in evidence).")
w("- **inapplicable-to-fork**: the code path differs or does not exist in the fork.")
w("- **feature-or-intentional**: a feature request or intended behaviour; evidence names the product decision.")
w("- **unconfirmed**: could not be confirmed here (missing environment or evidence).")
w("- **invalid-finding** / **not-actionable**: the claim is wrong / spam, empty, or a support question.\n")
fixed = [r for r in L if r["disposition"] == "confirmed-fixed"]
w(f"## Fixed: {len(fixed)} items in {len({c for r in fixed for c in r['fix_commit'].split()})} commits\n")
for sev in HI:
    rows = [r for r in fixed if r["severity"] == sev]
    if not rows: continue
    w(f"### {sev} ({len(rows)})\n")
    for r in sorted(rows, key=lambda r: int(r["id"].split("-")[1])):
        w(f"- {link(r)} {cut(r['title'], 90)} — `{r['fix_commit'][:9]}` — {cut(r['evidence'], 200)}"
          + (f" _Pending: {cut(r['pending'], 80)}_" if r["pending"] else ""))
    w("")
rest = Counter(r["severity"] for r in fixed if r["severity"] not in HI)
w(f"Plus {sum(rest.values())} functional/minor fixes ({', '.join(f'{k}: {v}' for k, v in rest.most_common())}); see ledger.csv.\n")
unf = [r for r in L if r["disposition"] == "confirmed-unfixed"]
w(f"## Not fixed: {len(unf)} confirmed items\n")
w("Higher-severity ones (blocker in each line); the minor rest are mostly 'deferred: minor' and listed in ledger.csv.\n")
for r in sorted([r for r in unf if r["severity"] in HI or r["severity"] == "functional"], key=lambda r: (HI + ["functional"]).index(r["severity"])):
    w(f"- {link(r)} [{r['severity']}] {cut(r['title'], 80)} — {cut(r['evidence'], 220)}")
w("\n## Verification still pending\n")
pend = Counter()
for r in fixed:
    p = r["pending"].lower()
    if "windows" in p: pend["Windows runtime"] += 1
    if "linux" in p: pend["Linux runtime"] += 1
    if "intel" in p: pend["Intel Mac runtime"] += 1
for k, v in pend.items():
    w(f"- {k}: {v} fixed items were type-checked or unit-tested only (no {k.split()[0]} host here).")
w("- Canary 180M speech model repin (upstream #2147, #1724, #1809, #2059, #2281): unit tests; one lane downloaded and transcribed "
  "fixtures on Apple silicon. Intel-Mac runtime pending.")
w("- The user asked for sanity testing only at integration: lane fixes were each tested with their own test file; the merged "
  "branch got one full Python run, a Swift build, cargo check (workspace, Windows, Linux) and a CLI start.\n")
open(f"{W}/LEDGER.md", "w").write("\n".join(out) + "\n")
print(len(out), "lines")
