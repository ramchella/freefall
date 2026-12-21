//! The hard deny on rm -rf and dd does not depend on how the arguments are
//! arranged (upstream #2249, #1300); tests/test_gate_split_flags.py checks
//! the Python gate, and the parity fixture holds these texts too.

use freefall_gate::{deny_text, normalize_for_deny};

#[test]
fn every_arrangement_is_denied() {
    for t in [
        "rm -r -f ~/Documents",
        "rm -f -r /",
        "rm -R -f ~",
        "rm -r -i -f ~/Documents",
        "rm -v -r -f ~",
        "rm --recursive --force ~/Documents",
        "rm --force --recursive ~/Documents",
        "rm -r --force ~",
        "/bin/rm -r -f /",
        "dd of=/dev/disk0 if=/dev/zero",
        "dd bs=1m if=/dev/zero of=/dev/disk0",
        "cat image.iso | dd of=/dev/disk2 bs=4m",
    ] {
        assert!(deny_text(&normalize_for_deny(t)), "{t}");
    }
}

#[test]
fn ordinary_commands_and_prose_are_not_denied() {
    for t in [
        "rm -r build",
        "rm -f stale.lock",
        "rm --preserve-root -f x",
        "rm --recursive build",
        "dd --version",
        "add if= value",
        "middle of= text",
        "Odd if=1 of=2 in the table",
    ] {
        assert!(!deny_text(&normalize_for_deny(t)), "{t}");
    }
}

#[test]
fn long_option_runs_stay_within_the_backtrack_limit() {
    // A search that hits the limit is an error, which deny_text reads as a
    // deny; these runs hold no pair, so they must be read through.
    let r50 = format!("rm -{} ", "r".repeat(50));
    for unit in ["rm -r ", "rm -r -i ", r50.as_str(), "dd bs=1 ", "dd dd ", "rm -f -v "] {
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
