import json, subprocess, sys, time
RAW = sys.argv[1]
pulls = [json.loads(l) for l in open(f"{RAW}/pulls.jsonl")]
issues = [json.loads(l) for l in open(f"{RAW}/issues_open_raw.jsonl")]
issues = [i for i in issues if not i["is_pr"]]

PR_FIELDS = """number additions deletions changedFiles
 closingIssuesReferences(first:10){nodes{number}}
 comments(first:40){totalCount nodes{author{login} body createdAt}}
 reviews(first:20){totalCount nodes{author{login} state body comments(first:20){nodes{path line body}}}}
 files(first:100){totalCount nodes{path additions deletions}}"""
ISSUE_FIELDS = """number
 comments(first:60){totalCount nodes{author{login} body createdAt}}
 timelineItems(first:60, itemTypes:[CROSS_REFERENCED_EVENT, CONNECTED_EVENT]){nodes{
   ... on CrossReferencedEvent{source{... on PullRequest{number state} ... on Issue{number state}}}
   ... on ConnectedEvent{subject{... on PullRequest{number state}}}}}"""

def run(kind, nums, fields, out):
    with open(out, "w") as f:
        for k in range(0, len(nums), 25):
            chunk = nums[k:k+25]
            q = "{repository(owner:\"walidboulanouar\",name:\"freefall\"){" + " ".join(
                f"n{n}:{kind}(number:{n}){{{fields}}}" for n in chunk) + "}}"
            for attempt in range(5):
                r = subprocess.run(["gh","api","graphql","-f",f"query={q}"],capture_output=True,text=True)
                if r.returncode == 0:
                    break
                print("retry", kind, chunk[0], r.stderr[:200], file=sys.stderr); time.sleep(10*(attempt+1))
            else:
                raise SystemExit(f"failed {kind} {chunk}")
            data = json.loads(r.stdout)["data"]["repository"]
            for n in chunk:
                f.write(json.dumps(data[f"n{n}"]) + "\n")
            print(kind, k+len(chunk), "/", len(nums), file=sys.stderr, flush=True)

run("pullRequest", [p["number"] for p in pulls], PR_FIELDS, f"{RAW}/pr_discussion.jsonl")
run("issue", [i["number"] for i in issues], ISSUE_FIELDS, f"{RAW}/issue_discussion.jsonl")
