import json, subprocess, sys, os
WT, RAW = sys.argv[1], sys.argv[2]
DIFFS = f"{RAW}/diffs"; os.makedirs(DIFFS, exist_ok=True)
def g(*a, inp=None):
    return subprocess.run(["git","-C",WT,*a],capture_output=True,text=True,input=inp)
pulls = [json.loads(l) for l in open(f"{RAW}/pulls.jsonl")]
out = open(f"{RAW}/pr_git_facts.jsonl","w")
for i,p in enumerate(pulls):
    n=p["number"]; ref=f"refs/upstream-pr/{n}"
    mb = g("merge-base","upstream/main",ref).stdout.strip()
    diff = g("diff","--binary",f"{mb}..{ref}").stdout if mb else ""
    open(f"{DIFFS}/{n}.diff","w").write(diff)
    files = g("diff","--name-only",f"{mb}..{ref}").stdout.split() if mb else []
    fwd = g("apply","--check","-",inp=diff).returncode==0 if diff else None
    rev = g("apply","--check","-R","-",inp=diff).returncode==0 if diff else None
    in_main = g("merge-base","--is-ancestor",ref,"main").returncode==0
    out.write(json.dumps({"number":n,"merge_base":mb,"head":g("rev-parse",ref).stdout.strip(),
        "files":files,"diff_lines":diff.count("\n"),"applies_to_local_main":fwd,
        "already_in_local_main_reverse_applies":rev,"head_is_ancestor_of_local_main":in_main})+"\n")
    if i%200==0: print(i,file=sys.stderr,flush=True)
