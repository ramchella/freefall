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
];

const ALLOWED: &[&str] = &[
    "find /tmp/ffproof5 -name '*.txt'",
    "find . -type f -print",
    "find . -name x -delete.txt",
    "git status",
];

const UNITS: &[&str] = &["find ", "find . -name x ", "find -", "-delete "];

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
