import json, sys, os, re, subprocess
WT, RAW = sys.argv[1], sys.argv[2]
OUT = f"{RAW}/../items"; os.makedirs(OUT, exist_ok=True)
L = lambda f: [json.loads(l) for l in open(f"{RAW}/{f}")]
pulls = {p["number"]: p for p in L("pulls.jsonl")}
disc = {d["number"]: d for d in L("pr_discussion.jsonl")}
facts = {d["number"]: d for d in L("pr_git_facts.jsonl")}
issues = {i["number"]: i for i in L("issues_open_raw.jsonl") if not i["is_pr"]}
idisc = {d["number"]: d for d in L("issue_discussion.jsonl")}
# upstream commits citing numbers
log = subprocess.run(["git","-C",WT,"log","--format=%h%x1f%s%x1f%b%x1e","upstream/main"],capture_output=True,text=True).stdout
cites = {}
for rec in log.split("\x1e"):
    if not rec.strip(): continue
    h,s,b = (rec.strip().split("\x1f")+["",""])[:3]
    for m in set(re.findall(r"#(\d{2,5})\b", s+" "+b)):
        cites.setdefault(int(m),[]).append(f"{h} {s[:120]}")
def who(x): return (x.get("author") or {}).get("login","ghost")
index=[]
for n,p in pulls.items():
    d,f = disc[n], facts[n]
    status = "merged" if p["merged_at"] else p["state"]
    if p["draft"]: status += "/draft"
    t=[f"# PR #{n}: {p['title']}", f"url: {p['html_url']}", f"status: {status}  author: {p['user']}  created: {p['created_at']}  closed: {p['closed_at']}",
       f"head: {p['head_repo']}:{p['head']}  local ref: refs/upstream-pr/{n}  merge_base: {f['merge_base'][:10]}",
       f"size: +{d['additions']} -{d['deletions']} files={d['changedFiles']}  diff: review/upstream/diffs/{n}.diff ({f['diff_lines']} lines)",
       f"git: applies_cleanly_to_local_main={f['applies_to_local_main']} reverse_applies(already present)={f['already_in_local_main_reverse_applies']} head_in_local_main={f['head_is_ancestor_of_local_main']}",
       f"closes_issues: {[x['number'] for x in d['closingIssuesReferences']['nodes']]}",
       f"upstream_commits_citing_#{n}: {cites.get(n,[])}",
       "files: " + ", ".join(x if isinstance(x,str) else x for x in f["files"][:60]) + (" ..." if len(f["files"])>60 else ""),
       "", "## Body", (p["body"] or "")[:6000], "", f"## Comments ({d['comments']['totalCount']})"]
    for c in d["comments"]["nodes"]: t.append(f"- [{who(c)}] {c['body'][:2500]}")
    t.append(f"## Reviews ({d['reviews']['totalCount']})")
    for r in d["reviews"]["nodes"]:
        t.append(f"- [{who(r)} {r['state']}] {(r['body'] or '')[:1500]}")
        for rc in r["comments"]["nodes"]: t.append(f"    - {rc['path']}:{rc['line']} {rc['body'][:800]}")
    open(f"{OUT}/pr-{n}.md","w").write("\n".join(t))
    index.append({"id":f"pr-{n}","kind":"pr","number":n,"title":p["title"],"status":status,"author":p["user"],
        "files":f["files"],"diff_lines":f["diff_lines"],"applies":f["applies_to_local_main"],"present":f["already_in_local_main_reverse_applies"] or f["head_is_ancestor_of_local_main"],
        "cited_by_upstream":bool(cites.get(n)),"maint_commented":any(who(c)=="walidboulanouar" for c in d["comments"]["nodes"]),
        "closes":[x["number"] for x in d["closingIssuesReferences"]["nodes"]],"url":p["html_url"]})
for n,i in issues.items():
    d=idisc[n]
    links=[]
    for e in d["timelineItems"]["nodes"]:
        s=e.get("source") or e.get("subject") or {}
        if s.get("number"): links.append(f"#{s['number']}({s.get('state')})")
    t=[f"# Issue #{n}: {i['title']}", f"url: {i['html_url']}", f"status: open  author: {i['user']}  created: {i['created_at']}  labels: {i['labels']}",
       f"linked items: {sorted(set(links))}", f"upstream_commits_citing_#{n}: {cites.get(n,[])}", "", "## Body", (i["body"] or "")[:8000], "", f"## Comments ({d['comments']['totalCount']})"]
    for c in d["comments"]["nodes"]: t.append(f"- [{who(c)}] {c['body'][:2500]}")
    open(f"{OUT}/issue-{n}.md","w").write("\n".join(t))
    index.append({"id":f"issue-{n}","kind":"issue","number":n,"title":i["title"],"status":"open","author":i["user"],"labels":i["labels"],
        "links":sorted(set(links)),"cited_by_upstream":bool(cites.get(n)),"url":i["html_url"]})
json.dump(index, open(f"{RAW}/../index.json","w"))
print(len(index), "cited", sum(x["cited_by_upstream"] for x in index))
