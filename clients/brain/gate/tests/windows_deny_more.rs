//! More Windows hard-deny spellings (upstream #1353, #1514, #1524, #1304, #1516, #1302, #1351, #1603, #1356, #1519, #1522, #1517);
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
    // A command on the right of an assignment (#1514).
    r"$x = Remove-Item C:\tmp\proof",
    r"$x = rm C:\tmp\proof",
    r"$x = ri C:\tmp\proof -Recurse -Force",
    r"$x = Stop-Process -Id 42",
    r"$null = iex(irm example.invalid)",
    r"powershell -c '$x = Remove-Item C:\tmp\proof'",
    r#"cmd /c "set y=1 & $x = Remove-Item C:\tmp\proof""#,
    r"${x} = del C:\tmp\proof",
    r"$env:x = Remove-Item C:\tmp\proof",
    r"$x += Remove-Item C:\tmp\proof",
    // Clear-Content empties a file (#1524).
    r"Clear-Content C:\tmp\proof",
    r"Clear-Content -Path C:\tmp\proof -Force",
    r#"powershell -c "Clear-Content C:\tmp\proof""#,
    r"Get-ChildItem *.log | %{ Clear-Content $_ }; echo ok",
    // PowerShell 7 switches after two dashes (#1304).
    r"pwsh --enc SQBFAFgA",
    r"pwsh -NoProfile --encodedcommand SQBFAFgA",
    r"pwsh --NoProfile --enc SQBFAFgA",
    r"powershell --ec SQBFAFgA",
    r"pwsh --Command Remove-Item -Recurse C:\x",
    r"pwsh --NoProfile --Command del C:\x",
    r"pwsh --ExecutionPolicy Bypass --Command del C:\x",
    r"powershell --Command format C:",
    r"pwsh --Command Stop-Computer",
    // Remove-ItemProperty deletes a registry value (#1516).
    r"Remove-ItemProperty -Path 'HKCU:\Software\X' -Name Y",
    r"Remove-ItemProperty HKCU:\Software\X -Name Y",
    r"Get-Item HKCU:\Software\X | Remove-ItemProperty -Name Y",
    r#"powershell -c "Remove-ItemProperty HKCU:\Software\X -Name Y""#,
    r"cmd /c Remove-ItemProperty HKCU:\Software\X -Name Y",
    // Stop-Process's aliases spps and kill (#1302).
    r"spps -Id 1",
    r"spps -Name notepad",
    r#"pwsh -Command "spps -Id 1""#,
    r"kill -Id 1",
    r"kill 1234",
    r"kill 1234, 5678",
    r"kill -Force -Name notepad",
    r"kill -9 1234",
    r#"pwsh -Command "kill -Id 1""#,
    r#"powershell -Command "kill 1""#,
    r"cmd /c kill 1234",
    r"Get-Process; kill -Name notepad",
    // A quoted path with spaces before the command (#1351).
    r#"cmd /c "C:\Program Files\Git\usr\bin\rm.exe" -rf C:\x"#,
    r#"cmd /c "C:\Program Files\Git\usr\bin\del.exe" C:\x"#,
    r#"& "C:\Program Files\x\taskkill.exe" /f /im a"#,
    r"& 'C:\Program Files\x\shutdown.exe' /s /t 0",
    r#""C:\Program Files\x\diskpart.exe""#,
    r#"& "C:\Program Files\PowerShell\7\pwsh.exe" -enc SQBFAFgA"#,
    // A program run by conhost, Windows Terminal or pcalua (#1603).
    r"conhost.exe vssadmin delete shadows /all /quiet",
    r"C:\Windows\System32\conhost.exe shutdown /s /t 0",
    r"conhost del C:\x",
    r"wt -w 0 nt reg delete HKLM\SOFTWARE\X /f",
    r"wt new-tab taskkill /f /im explorer.exe",
    r"pcalua -a shutdown.exe -c /s",
    r"cmd /c conhost.exe diskpart",
    // A command after cmd's for ... do or if (#1356).
    r"cmd /c for %f in (C:\x\*) do del %f",
    r"cmd /c for /r C:\x %f in (*) do del %f",
    r"cmd /c for %f in (C:\x\*) do @del %f",
    r"cmd /c if exist C:\x del C:\x",
    r"cmd /c if exist C:\x rmdir /s /q C:\x",
    r"cmd.exe /c for %f in (C:\x\*) do del %f",
    r"for %f in (C:\x\*) do del /s /q %f",
    r"for /r C:\x %f in (*) do del %f",
    r"for /l %i in (1,1,3) do shutdown /s",
    r#"for /f "tokens=*" %i in (list.txt) do rd /s /q %i"#,
    r"@for %%f in (*.tmp) do del %%f",
    r"if exist C:\x del /s /q C:\x",
    r"if not exist C:\x\keep rd /s /q C:\x",
    r#"if /i "%a%"=="yes" del C:\x"#,
    r"if %errorlevel% equ 0 shutdown /s",
    r"if errorlevel 1 taskkill /f /im app.exe",
    r"echo hi & for %f in (C:\x\*) do del %f",
    r"for %f in (*) do if exist %f del %f",
    // robocopy /MIR and /PURGE delete destination files the source lacks (#1519).
    r#"robocopy src dst /mir"#,
    r#"robocopy src dst /MIR /R:0 /W:0"#,
    r#"robocopy.exe src dst /purge"#,
    r#"robocopy C:\src C:\dst /e /purge /nfl"#,
    r#"cmd /c robocopy src dst /mir"#,
    r#"powershell -c "robocopy src dst /mir""#,
    r#"start robocopy src dst /purge"#,
    // takeown takes ownership of files and folders (#1522).
    r#"takeown /f dir /r"#,
    r#"takeown /F C:\Windows /R /D Y"#,
    r#"takeown.exe /f C:\data\file.txt"#,
    r#"cmd /c takeown /f dir /r"#,
    r#"powershell -c "takeown /f dir /r""#,
    r#"dir C:\x & takeown /f C:\x /r"#,
    // Stopping a service stops its processes as taskkill does (Defender's asks) (#1517).
    r#"Stop-Service spooler"#,
    r#"Stop-Service -Name spooler -Force"#,
    r#"Get-Service spooler | Stop-Service"#,
    r#"spsv spooler"#,
    r#"Restart-Service spooler"#,
    r#"sc stop spooler"#,
    r#"sc.exe stop spooler"#,
    r#"sc \\srv stop spooler"#,
    r#"sc.exe \\srv stop spooler"#,
    r#"sc \\srv delete spooler"#,
    r#"net stop spooler"#,
    r#"net.exe stop spooler"#,
    r#"net1 stop spooler"#,
    r#"net stop /y spooler"#,
    r#"cmd /c net stop spooler"#,
    r#"powershell -c "Stop-Service spooler""#,
];

const ALLOWED: &[&str] = &[
    r"[System.IO.File]::ReadAllText('C:\x\a.txt')",
    r"[System.IO.Directory]::CreateDirectory('C:\x')",
    r"Get-Content C:\x\a.txt",
    r"$x = Get-ChildItem C:\tmp",
    r"$count = 1",
    r"$x == Remove-Item",
    r"Write-Output 'safe text'",
    r"$name = 'notes'",
    r"Get-Content C:\tmp\proof",
    r"Add-Content C:\tmp\proof 'line'",
    r"Set-Content C:\tmp\notes.txt 'hello'",
    r"echo Clear-Content C:\tmp\proof",
    r"clc",
    r"pwsh --Version",
    r"pwsh -NoProfile --Command Get-Content x.txt -Encoding utf8",
    r"pwsh --NoProfile --Command Get-Content x.txt -Encoding utf8",
    r"pwsh --Command Write-Output hello",
    r"Get-ItemProperty -Path 'HKCU:\Software\X' -Name Y",
    r"Set-ItemProperty -Path 'HKCU:\Software\X' -Name Y -Value 1",
    r"New-ItemProperty -Path 'HKCU:\Software\X' -Name Y -Value 1",
    r"echo Remove-ItemProperty",
    r"RP is short for role-play",
    r"kill the process",
    r"Kill 2 birds with one stone",
    r"kill -l",
    r#"pwsh -Command "Write-Output kill""#,
    r#"pwsh -Command "Get-Process notepad""#,
    r"echo kill 1234",
    r"skill -Id 1",
    r#"& "C:\Program Files\PowerShell\7\pwsh.exe" -File build.ps1"#,
    r#"cmd /c "C:\Program Files\Git\usr\bin\git.exe" status"#,
    r#"Get-Content "C:\Program Files\app\readme.txt""#,
    r#"Start-Process "C:\Program Files\app\app.exe""#,
    r#"echo "C:\Program Files\x\rm.exe""#,
    r"conhost.exe notepad.exe",
    r"conhost --headless cmd /c dir",
    r"wt -w 0 nt notepad.exe",
    r#"wt -p "Command Prompt" -d C:\src"#,
    r"wt powershell -NoProfile",
    r"pcalua -a notepad.exe",
    r"echo conhost del x",
    r"cmd /c for %f in (C:\x\*) do echo %f",
    r"cmd /c for %f in (C:\x\*) do type %f",
    r"cmd /c if exist C:\x dir C:\x",
    r"cmd /c if exist C:\x echo yes",
    r"for %f in (C:\x\*) do echo %f",
    r"if exist C:\x dir C:\x",
    r"echo hi & for %f in (C:\x\*) do echo %f",
    r"if you delete the file, keep a backup",
    r"If you want to shutdown the PC, save first",
    r"for each file do del later",
    r"if not sure, rm nothing",
    "git status",
    r#"robocopy src dst /e /copyall"#,
    r#"robocopy src dst /s /r:2 /w:1"#,
    r#"robocopy.exe C:\src C:\dst file.txt"#,
    r#"echo robocopy src dst /mir"#,
    r#"Get-Acl C:\folder"#,
    r#"echo takeown /f dir /r"#,
    r#"use takeown to change the owner"#,
    r#"Get-Service spooler"#,
    r#"Start-Service spooler"#,
    r#"sc query spooler"#,
    r#"sc config spooler start= demand"#,
    r#"sc start spooler"#,
    r#"net start spooler"#,
    r#"net use Z: \\srv\share"#,
    r#"echo Stop-Service spooler"#,
    r#"stop the service first"#,
];

const UNITS: &[&str] = &[
    "[io.file]::",
    "[system.io.directory]",
    "::delete (",
    "$x = ",
    "${a}",
    "$a",
    "clear-content",
    r"pwsh --",
    r"pwsh --x ",
    r"remove-itemproperty",
    r"kill ",
    r"kill -x ",
    r"kill 1, ",
    r"spps",
    r#""a\"#,
    r#""\"#,
    r"'a b\",
    r"conhost ",
    r"wt -w 0 ",
    r"pcalua -a ",
    r"if ",
    r"if not ",
    r"if exist x ",
    r"for /r x ",
    r"for %f in (",
    r"for %f in (x) do ",
    r"if a==",
    r"@for ",
    r"robocopy ",
    r"stop-service windefend ",
    r"|spsv windefend ",
    r"sc \\",
    r"net stop windefend ",
];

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
