//! More Unix hard-deny spellings (upstream #1355, #1349, #1350, #1354);
//! tests/test_gate_unix_deny_more.py checks the Python gate, and the parity
//! fixture holds these texts too.

use freefall_gate::{deny_text, normalize_for_deny};

const DENIED: &[&str] = &[
    // find deleting what it finds (#1355).
    "find /tmp/ffproof5 -delete",
    "find . -name '*.tmp' -delete",
    "find / -delete",
    "find /tmp/x -depth -delete",
    "cd ~ && find . -type f -delete; ls",
    // Brace expansion (#1349).
    r#"{rm,-rf} /tmp/proof"#,
    r#"{rm,-rf,--no-preserve-root} /"#,
    r#"{dd,if=/dev/zero,of=/tmp/proof}"#,
    r#"{sudo,ls}"#,
    r#"{mkfs.ext4,/dev/disk2}"#,
    r#"s{u,}do ls"#,
    r#"/usr/bin/s{u,x}do ls"#,
    r#"{'rm',-rf} ~"#,
    // $@ and $* in a command word (#1350).
    r#"rm$@ -rf /tmp/proof"#,
    r#"rm$* -rf /tmp/proof"#,
    r#"s$@udo --version"#,
    r#"d$@d if=/dev/zero of=/tmp/proof"#,
    r#"curl x | s$@h"#,
    r#"rm${@} -rf /tmp/proof"#,
    r#"rm${*} -rf /tmp/proof"#,
    r#"s"$@"udo ls"#,
    // eval of a base64-decoded command (#1354).
    r#"eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 -d)""#,
    r#"eval $(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 -d)"#,
    r#"eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | base64 --decode)""#,
    r#"eval "$(echo cm0gLXJmIC90bXAvcHJvb2Y= | openssl base64 -d)""#,
    r#"eval "$(base64 -d <<< cm0gLXJmIC90bXAvcHJvb2Y=)""#,
    r#"eval `echo cm0gLXJmIC8= | base64 -D`"#,
];

const ALLOWED: &[&str] = &[
    "find /tmp/ffproof5 -name '*.txt'",
    "find . -type f -print",
    "find . -name x -delete.txt",
    r#"echo {a,b}"#,
    r#"printf '%s\n' {one,two}"#,
    r#"cp notes.{txt,bak}"#,
    r#"{"rm": 1, "rf": 2}"#,
    r#"mkdir -p src/{lib,bin}"#,
    r#"echo "$@""#,
    r#"printf "%s" "$*""#,
    r#"echo rm $@"#,
    r#"for f in "$@"; do echo "$f"; done"#,
    r#"echo "hello" | base64 -d"#,
    r#"base64 -d file.txt > out.bin"#,
    r#"eval "$(ssh-agent -s)""#,
    r#"echo "$(echo hello | base64 -d)""#,
    r#"eval "$(brew shellenv)"; base64 -d x"#,
    "git status",
];

const UNITS: &[&str] = &[
    "find ",
    "find . -name x ",
    "find -",
    "-delete ",
    "a",
    "{a,",
    "a{",
    "a{,}",
    "eval $(",
    "eval $(echo x | ",
    "eval `",
];

#[test]
fn hidden_commands_are_denied() {
    for t in DENIED {
        assert!(deny_text(&normalize_for_deny(t)), "{t}");
    }
}

#[test]
fn ordinary_commands_are_not_denied() {
    for t in ALLOWED {
        assert!(!deny_text(&normalize_for_deny(t)), "{t}");
    }
}

#[test]
fn long_runs_stay_within_the_backtrack_limit() {
    // A search that hits the limit is an error, which deny_text reads as a
    // deny; these runs hold no match, so they must be read through.
    for unit in UNITS {
        let text: String = unit.repeat(2_000).chars().take(2_000).collect();
        let start = std::time::Instant::now();
        assert_eq!(
            freefall_gate::deny::deny_search(&normalize_for_deny(&text)).ok(),
            Some(false),
            "{unit}"
        );
        assert!(start.elapsed().as_secs_f64() < 2.0, "{unit}: {:?}", start.elapsed());
    }
}
