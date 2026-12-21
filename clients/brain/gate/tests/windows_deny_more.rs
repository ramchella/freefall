//! More Windows hard-deny spellings (upstream #1353, #1514, #1524);
//! tests/test_gate_windows_deny_more.py checks the Python gate, and the
//! parity fixture holds these texts too.

use freefall_gate::windows_deny_text;

const DENIED: &[&str] = &[
    // The .NET delete calls (#1353).
    r"[System.IO.File]::Delete('C:\x\a.txt')",
    r"[System.IO.Directory]::Delete('C:\x', $true)",
    r"powershell [System.IO.File]::Delete('C:\x\a.txt')",
    r"Get-ChildItem C:\x; [System.IO.File]::Delete('C:\x\a.txt')",
    r"[IO.File]::Delete('C:\x\a.txt')",
    r#"[System.IO.File]::Delete("C:\x\a.txt")"#,
];

const ALLOWED: &[&str] = &[
    r"[System.IO.File]::ReadAllText('C:\x\a.txt')",
    r"[System.IO.Directory]::CreateDirectory('C:\x')",
    r"Get-Content C:\x\a.txt",
    "git status",
];

const UNITS: &[&str] = &["[io.file]::", "[system.io.directory]", "::delete ("];

#[test]
fn hidden_deletes_are_denied() {
    for t in DENIED {
        assert!(windows_deny_text(t), "{t}");
    }
}

#[test]
fn ordinary_commands_are_not_denied() {
    for t in ALLOWED {
        assert!(!windows_deny_text(t), "{t}");
    }
}

#[test]
fn long_runs_stay_fast() {
    // A search that hits the backtrack limit denies (fails closed); these
    // runs hold no match, so they must be read through.
    for unit in UNITS {
        let text: String = unit.repeat(2_000).chars().take(2_000).collect();
        let start = std::time::Instant::now();
        assert!(!windows_deny_text(&text), "{unit}");
        assert!(start.elapsed().as_secs_f64() < 2.0, "{unit}: {:?}", start.elapsed());
    }
}
