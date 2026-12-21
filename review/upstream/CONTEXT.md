# Upstream review: shared context for reviewers

Review started 2026-12-21T11:24:42Z.
- upstream = walidboulanouar/freefall, upstream/main = 67d375713405aab12cea4bc5eadab121d822af71
- origin   = ramchella/freefall (the fork), local main = ddef0673ca0b407a9de2141885a24be9506dba79
- Local main CONTAINS upstream/main (23 commits ahead, 0 behind). Anything in upstream/main is in the fork.
- Review worktree (branch codex/upstream-review, from main): /Users/ramchella/dev/freefall-upstream-review
- Venv: /Users/ramchella/dev/freefall-upstream-review/.venv (python 3.13, editable install, dev extras)

## Where things are
- Item digests: review/upstream/items/{pr,issue}-N.md (body, comments, reviews, files, git facts)
- PR diffs vs. their merge-base: review/upstream/diffs/N.diff ; PR heads: git refs refs/upstream-pr/N
- index.json: one row per item
- Code: src/freefall (Python "brain"), app/ (Swift macOS app), clients/ (Rust: core, brain, windows, linux, protocol), protocol/, tests/, scripts/

## Upstream workflow quirk
The upstream maintainer (walidboulanouar) rarely merges PRs. They usually re-implement or squash a contributor's
change into their own commit on main ("taken into the main tree", "credited as co-author"), then close the PR.
So a CLOSED PR may be present in the fork under different code. Check the code, not the PR state.
Upstream main history is squashed (57 commits); commit messages often cite #N.

## Fork-specific behaviour that must be preserved (commits upstream/main..main)
- Live actions need individual confirmation; a declined confirmation pauses Live and stops model retries;
  native voice input stops on cancel (079de0b, b04ae70).
- LM Studio provider selection; a separately identified macOS development bundle (9db32a0).
- Live requests route through the user's selected desktop models; native focus is verified (09b5b9d).
- Live page scrolling verified/interruptible in a private native window (4ec19d8); voice request tracing (6cb00aa).
- Stalled native fixture reads time out and are reaped (fbeb09a).
- Dependency pins: the fork deliberately KEEPS mcp==1.30.0 (MCP 1.x API used by the server; 2.x broke it),
  websockets==15.0.1 (reports malformed handshakes; 17.x broke startup/logging), the Parakeet speech model
  download pin (59be9e4, model bytes unchanged), the Intel-Mac runtime pins (onnxruntime) and the
  SymPy-compatible mpmath pin. Do not recommend raising these without proving the behaviour that justified the pin.
- Rust: fancy-regex 0.21.0, windows 0.101.0, x11rb 0.14.0, pipewire 0.10.1 already taken.

## Known baseline test failures on local main (before any change)
11 failures from `pytest -p no:cacheprovider -q` (10 min run):
- tests/test_stream_repeats.py::test_a_live_tool_call_delivered_again_runs_once
  -> AttributeError: 'LiveAgent' object has no attribute 'declined_turn' (src/freefall/live/agent.py:528)
- tests/test_voice_e2e.py (6 cases): an unexpected error event ("... no verdict") in the session
- tests/bench/everyday_requests (4 cases)
These are fork regressions to investigate; they are NOT caused by the reviewer.

## Rules
- Do not post to GitHub, push, or open PRs. Read-only GitHub access via `gh` is fine.
- Never modify /Users/ramchella/dev/freefall (the user's main checkout, it has uncommitted work).
- Windows/Linux runtime behaviour cannot be run here (macOS arm64). Rust code for those targets can be type-checked
  only if the target is installed; otherwise mark Windows/Linux runtime verification as pending.

## Fixes already made on codex/upstream-review (lane branches start from 1e7e209)
- 79c80fa: test fixture for LiveAgent.declined_turn (fork baseline).
- 1e7e209: windows crate back to =0.62.2 (fork's merged Dependabot bump 0.101.0 broke `make check-windows`, BSTR Display).
  pipewire 0.10.1 / x11rb 0.14.0 / fancy-regex 0.21.0 kept (verified to build, incl. --features pipewire on Linux).
- Fork-intentional (do NOT "fix"): with decider=local and an app client, done-verification asks the planner
  (providers.base.verify_visible) — 09b5b9d. It makes tests/test_voice_e2e.py (6) and tests/bench/everyday_requests (4)
  fail with "model said done but step_done returned no verdict". Those 10 failures are a known baseline; ignore them.

## Verification toolbox (macOS arm64 host)
- Python, in a lane worktree <WT>: `cd <WT> && PYTHONPATH=<WT>/src /Users/ramchella/dev/freefall-upstream-review/.venv/bin/python -m pytest -p no:cacheprovider -q tests/<file>.py`
  (run targeted test files; the whole suite takes ~10 min — run it only if you changed something cross-cutting).
  Lint: `/Users/ramchella/dev/freefall-upstream-review/.venv/bin/python -m ruff check <files>` if ruff is installed in the venv.
- Swift (macOS app): `cd <WT>/app && scripts/test.sh --filter <SuiteOrTest>` (first build per worktree takes a few minutes).
- Rust: always set `CARGO_TARGET_DIR=/private/tmp/claude-501/s/899540465239/scratchpad/target-<lane>`.
  Host tests: `cargo test --locked --manifest-path clients/Cargo.toml -p <crate>`.
  Windows type-check (no runtime): `make check-windows` (toolchain 1.98.1 + x86_64-pc-windows-msvc installed).
  Linux type-check: `make check-linux`.
  Linux RUNTIME tests via Docker (aarch64 Linux VM is running):
    docker run --rm -v <WT>/clients:/src/clients:ro -v freefall-linux-target:/target -v freefall-cargo-reg:/usr/local/cargo/registry \
      -e CARGO_TARGET_DIR=/target rust:1.98.1-bookworm bash -c 'apt-get update -qq >/dev/null; apt-get install -y -qq --no-install-recommends libpipewire-0.3-dev clang >/dev/null; cd /src && cargo test --locked --manifest-path clients/Cargo.toml -p freefall-linux'
    (add `--features pipewire` when relevant). Docker volumes are shared between lanes: if two lanes collide, use
    a lane-specific target volume name (freefall-linux-target-<lane>).
- Windows runtime behaviour cannot be verified here: say "Windows runtime verification pending".

## Fix rules (architect bar: accept only valid, applicable, well-fitting fixes)
- Reproduce first with the smallest reliable test through the real entry point; show it FAILS before the fix and PASSES after.
- Use the upstream patch when it fits this fork's architecture and preserves fork behaviour; adapt it when code diverged;
  write your own when the upstream patch is wrong. A PR's diff is a candidate, not proof of cause.
- Fix the stage that is actually wrong (e.g. dedupe at the source of a double dispatch, not a debounce downstream).
- Do not change dependency pins (mcp, websockets, onnxruntime, mpmath, Parakeet revision) unless you prove the pin's
  original reason no longer holds. Do not add new dependencies.
- No speculative hardening, no refactors, no unrelated cleanup. Feature requests are not fixes: classify them.
- One focused commit per root-cause cluster. Message: imperative summary, a body explaining user-visible symptom,
  cause and verification, and the upstream refs, e.g. "(upstream #123, #456)". End with the line
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Commit only to your lane branch. Never push.

## NEVER use `git stash` (added mid-run after a collision)
The stash is SHARED by every worktree of this repository: a stash pushed in one lane can be popped by another lane, swapping
uncommitted work between lanes. To test against the parent commit, use a temporary detached worktree
(`git worktree add --detach /private/tmp/claude-501/s/899540465239/scratchpad/tmp-<lane>-<n> <sha>`) or `git diff > file` +
`git checkout -- <files>` + `git apply file`. Before committing, check `git status` and commit only files that belong to your fix.
