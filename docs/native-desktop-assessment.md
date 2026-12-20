# Freefall desktop architecture and validation

Baseline: upstream commit `67d3757`, reviewed 20 December 2026. The repository ships a shared Python engine, a Swift macOS app and a Rust Windows preview. The MIT license covers the application. Model weights have separate licenses.

```text
macOS · microphone + ScreenCaptureKit + AX         Windows · WGC + UI Automation
                    ↕                                         ↕
                    └──── local WebSocket / protocol v1 ───────┘
                                        ↕
                     Python session, task list and cancellation
                         ├─ recognized phrase → instant command
                         ├─ local STT → text + latest frame → planner
                         └─ Live audio + changed frames → model tool calls
                                        ↓
                     shared action checks → native executor
                                        ↓
               command result + fresh AX state or pixels → verify
```

## One spoken request

For “scroll down”, the native Mac client captures PCM. Push-to-talk can begin transcription during a pause. On release the session cleans the transcript, checks for a stop word, and matches the deterministic scroll. It uses the pointer or frame centre, checks the mode and risk, then dispatches one command. The client reports the outcome. For a complex request the planner instead streams command lines against the latest screen and element table. Python can assess risk while later lines arrive. Results and fresh observations determine whether to continue. Posting a click alone does not establish that the target reacted.

Live uses another path. A persistent provider session consumes audio and changed images together. Tool calls use the same dispatch machinery. The resolver tries the accessibility table first and can ask a visual grounder for a location. Gemini Live and Gemini Duplex use different transport adapters. Speech synthesis in the native app can use the system voice. Model audio is available in Live. A local STT selection blocks hosted Live audio.

| Responsibility | Shared implementation | macOS | Windows |
|---|---|---|---|
| Capture and coordinates | Timestamped frame metadata, ring buffer, coordinate mapping | ScreenCaptureKit, display points and Retina scaling, private app capture | Windows.Graphics.Capture, D3D11, pixel coordinates, per-monitor DPI |
| Observe and act | Element references, commands, risk assessment, acknowledgement and task state | AX reads and actions, Quartz events, background and Drive executors | UIA cache, Invoke/Value/Focus patterns, target window messages and SendInput backend |
| Voice and display | Local ONNX STT, provider adapters, Live agent, drawing protocol | Native microphone, speech output, menu-bar app and overlay | Shipping client is primarily text/console. Voice, overlay, consent UI and screen-reader interaction need native work |
| Interrupt | Session stop cancels jobs and drops pending work | Input tap, double Escape, takeover, optional stop shortcut | Low-level hooks, takeover and held-key release. Elevated foreground windows limit hook coverage |
| Distribution | Same orchestration code, model configuration, protocol fixtures | Swift app bundle, Python environment for source builds, bundled brain in DMG | Rust executable, embedded Python, WiX MSI. Windows CI checks install and removal |

Implementation entry points include `app/Sources/FreefallClient/{Audio,Capture,ClientSession,Executor}.swift`, `clients/core/src/backend.rs`, `clients/windows/src/`, `src/freefall/{audio,live,providers,server,brain,safety,tasks}/`, and `protocol/freefall-protocol.v1.json`. MCP uses the same session and gate. Desktop capabilities belong in the client handshake. Windows' headless launcher refuses Drive because it lacks the required interactive consent UI. Target binding, secure-field handling, stale-element checks and stop hooks belong beside native execution.

## Architecture decision

Keep the Python engine and its versioned wire contract. Share commands, provider selection, timing definitions and acceptance fixtures. Keep capture buffers, audio devices, focus and input state on the client that owns them. Windows already has a viable native execution adapter. Replacing the Swift app with Tauri to share UI code would put working audio, capture and permission handling back on the critical path. A future Windows UI can consume the same session events with Narrator-accessible native controls.

| Reference | What carries over |
|---|---|
| OpenAI Skydive | Continuous perception and streamed audio during execution are the relevant interaction benchmarks. Its published measurements use different models and tasks. [Technical overview](https://openai.com/index/meet-skydive/) |
| ThinkFlowLab openSkydive | Tauri, TypeScript and a Python bridge share protocol fixtures. Freefall already has fixtures across Swift, Rust and Python. [Repository](https://github.com/ThinkFlowLab/openSkydive) |
| Steelman OpenSkydive and Dexter | Local ASR, a separate planner and a small visual motor model are independently replaceable. Steelman reports sensitivity to MLX pointer latency. Keep Dexter optional and measure actual pointing success before enabling it. [Application](https://github.com/Steelman-Labs/open-skydive) · [Dexter](https://github.com/Steelman-Labs/dexter) |
| OpenDive | Electron with Cua Driver offers reviewed actions, background targets and deterministic commands. The useful comparison is time to a verified target change. [Repository](https://github.com/elreco/opendive) |

## Provider choices

- **Gemini Live** is the tested cloud candidate. Freefall's saved Gemini API key opened a `gemini-live-1` session, accepted synthetic PCM and returned 9,120 bytes in the first audio chunk. Only dummy audio was used for this probe. CLI OAuth is a separate authentication mechanism. [Google Live API](https://ai.google.dev/gemini-api/docs/live) · [Google CLI authentication guidance](https://geminicli.com/docs/resources/faq/)
- **OpenAI Realtime** provides speech-to-speech and tool calling. The adapter exists, but this Mac had no Freefall OpenAI key for a live comparison. [Realtime API](https://platform.openai.com/docs/guides/realtime)
- **LM Studio** served the installed 3.34 GB Gemma 3 4B model through Freefall's OpenAI-compatible adapter. It identified a generated red image. LM Studio listened on loopback. The smoke test rejected external socket connections in the Python process. This checks the exercised inference route only. [LM Studio API](https://lmstudio.ai/docs/developer/openai-compat)
- **Ollama** can serve vision models through the existing provider interface. **MLX** is an optional Apple-silicon runtime behind that interface. Neither should be a required dependency of the shared engine. [Ollama vision](https://docs.ollama.com/capabilities/vision) · [MLX](https://github.com/ml-explore/mlx)
- **Holo 3.1** offers small computer-use checkpoints. **Qwen 3.5 4B** is another image-to-text candidate. Serving an image proves input compatibility only. Compare decoded actions, coordinate conventions, time to first command and memory on both platforms before selecting either. [Holo model sizes](https://hcompany.ai/blog/holo3.1) · [Qwen model card](https://huggingface.co/Qwen/Qwen3.5-4B)
- **Whisper Small** and **Parakeet v3** both transcribed the generated “Scroll down” clip on this Mac. The engine can prewarm the selected ONNX model. No model weights are distributed in this branch. [Whisper](https://github.com/openai/whisper) · [Parakeet](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3)

## Build and repeat the measurements

Mac: use Python 3.12 or 3.13 for the native STT extra. Run `make app`, then `open app/build/Freefall.app`. Source builds use a stable local signing identity and record the checkout's Python location in the user's Freefall support directory. Check the **app's** readiness after opening it. The CLI has its own permission context.

For local inference, start `lms server start --bind 127.0.0.1 --port 1234`, load `google/gemma-3-4b` in LM Studio, install the speech files with `.venv/bin/freefall speech-model install parakeet:v3`, and run `.venv/bin/freefall serve --config docs/profiles/local-lmstudio.toml --port 8794 --only-named-hosted`. Connect the native client to that port. The profile selects local transcription, local risk assessment and a loopback planner. The desktop app can instead start its own brain for cloud Live. Choose Gemini Live in Voice settings, enable spoken replies and turn on Live after reviewing the app's sharing prompt. A selected local speech model must be deselected for cloud Live.

Windows: use the pinned Rust toolchain and Python 3.13 on x64 Windows. Run the Windows workflow in `.github/workflows/ci.yml` for the Rust tests, UIA fixture and Python suite. Build with `pwsh clients/windows/packaging/build-msi.ps1 -HostPython python` and run `clients/windows/packaging/check-msi.ps1 -Msi <built-msi>` on that machine. Packaging is distinct from validating a microphone, Narrator, access to elevated windows, keyboard-free stop and mixed-DPI displays.

## Baseline measurements

M2 MacBook Air, 8 CPU cores, 10 GPU cores, 16 GB unified memory, macOS 27.2.1, Python 3.12.3. Measurements were taken on the active workstation during development. The installed release completed its isolated five-step dry-run self-test in 4.4 s. The screen-capture CLI measured 179.1 ms median grab and 6.2 ms JPEG encoding at 1280 × 829 over 12 samples. The first local Gemma vision response took 30.3 s under load. These measurements do not support a claim of subsecond local vision.

Run `.venv/bin/python scripts/bench_speed.py --runs 5 --label m2-baseline` for the results below. This is the repository's simulated application with injected 300 ms STT, 1,200 ms first token and 400 ms decision delays. Times are milliseconds from end of speech, p50 / p95. Search waited for the planner. Scroll used zero planner calls, but waited for endpoint detection and STT.

| Task | Feedback | First action | Completion | Success |
|---|---:|---:|---:|---:|
| Scroll | 888 / 908 | 921 / 953 | 1113 / 1302 | 5/5 |
| Search | 856 / 1198 | 2269 / 2561 | 3313 / 3670 | 5/5 |
| Find | 822 / 858 | 2048 / 2190 | 4012 / 4096 | 5/5 |
| Click | 812 / 855 | 2523 / 2654 | 3035 / 3218 | 5/5 |
| Answer | 909 / 942 | — | 2785 / 2869 | 5/5 |

Baseline Windows results for this exact commit include a passing native desktop fixture and MSI install check. The Python job failed its simulated Safari switch and aggregate success-count assertions. This fork has no interactive Windows validation. [Native tests](https://github.com/walidboulanouar/freefall/actions/runs/50245912192/job/154969391810) · [MSI](https://github.com/walidboulanouar/freefall/actions/runs/50245912192/job/154969391858) · [Python tests](https://github.com/walidboulanouar/freefall/actions/runs/50245912192/job/154969391870)

## Native and local results

The baseline source app and the installed 0.3.0 release both completed the five-step demo with the disclosure gate intact. The development client subsequently ran a private Background session against the actual FixtureApp window. A separate AX reader checked the final result. No test answered a consequential prompt automatically.

| Test on the M2 | Observation |
|---|---|
| Scripted native search, original checkout | Focus and typing worked. Pressing Return required confirmation. With no interactive answer the task stopped, 0/1 verified. |
| Scripted native search, this branch | The fixture plan clicked its named Search button and opened result 2. AX verified the exact result, 1/1. First action 695 ms after speech ended, verified completion 1,657 ms. STT and planner were scripted. |
| Gemini Live, same window and recorded instruction | First action 1,941 ms. Three targets resolved through AX, with zero visual grounder calls. The client typed “JEV” and clicked the second result. The exact “Opened Jev result 2” check failed, 0/1. Four private frames reached the model. |
| LM Studio and Parakeet, same task | The transcript included “JEV.JEV”. Gemma produced a focus command after a 55.1 s first-token delay under load. Dispatch required a fresh frame and the task stopped, 0/1. The Python process used 9.63 s of user CPU, 3.95 s of system CPU and 412 MiB peak RSS. The separate model server is excluded. |
| Local voice interruption | Recorded “scroll down” dispatched a scroll after 1,355 ms. With its acknowledgement still outstanding, recorded “stop” reached Paused after 845 ms. Measured from the audio end event at the WebSocket client. This run simulated the executor. |
| Guide | A scripted point resolved to the search field through AX. The companion landed at (1426.8, 739.0) with the label “Search here”. Zero acting commands reached the client and the field stayed empty. A separate attempt held frames while the focused field could not be checked. |
| Drive | Private target and foreground process checked. Pointer movement worked. Window ownership checks refused the click and scroll. The search label stayed unchanged. Drive success remains unverified. |
| Permissioned release GUI and branch engine | On loopback in Dry-run with only FixtureApp shared, the release showed Ready, reported incoming frames and acknowledged a simulated scroll. Talk entered and exited recording using the granted microphone. Playing a synthesized phrase through the system output did not produce a verified scroll. |

The synthetic model benchmark uses checked-in WAVs, creates its own solid red image and rejects non-loopback Python socket connections and DNS lookups. These are process-level checks. They do not inspect other processes or establish machine-wide network isolation. During the real local fixture run the same restrictions were active in the Python brain. With local speech selected the engine also refuses hosted Live. Choose the system voice for local spoken replies.

Run `.venv/bin/python scripts/bench_local_models.py --repeats 2` and repeat with `--stt whisper:small`. Times below are wall-clock milliseconds. Each row starts a new Python process and uses the same local Gemma model server. Single short utterances and concurrent workstation activity limit comparisons.

| Speech model | First “scroll down” | Warm “scroll down” | Warm “stop” twice | Correct transcripts | Gemma first token on red image |
|---|---:|---:|---:|---:|---:|
| Parakeet v3 | 5,506 | 203 | 110 / 118 | 4/4 | 26,913 |
| Whisper Small | 6,422 | 2,634 | 1,962 / 3,942 | 4/4 | 16,395 |

The local vision comparison reused the same generated red image. Each Gemma variant ran in its own loopback llama.cpp server, with the same FP16 vision projector, a 4,096-token context and one parallel request. The second request repeated the first prompt and image, allowing cache reuse. The Qwen measurement used LM Studio's MLX runtime. The sizes include the vision projector for Gemma. All five responses identified red.

| Model and runtime | Installed size | First request to first token | Repeat request to first token |
|---|---:|---:|---:|
| Gemma 3 4B Q4_K_M, llama.cpp | 3.34 GB | 15,561 ms | 458 ms |
| Gemma 3 4B Q8_0, llama.cpp | 4.98 GB | 18,951 ms | 4,887 ms |
| Qwen 3.5 0.8B 8-bit, MLX | 1.03 GB | 6,232 ms | Unmeasured |

These times start after model loading and cover one image question. UI targeting accuracy, novel frames and multi-step control require different tests. The installed local profile continues to use Gemma Q4 in LM Studio.

A separate Parakeet and Gemma run finished in 15.09 seconds. The Python process used 1.79 s of user CPU and 0.72 s of system CPU with 929 MiB maximum resident memory (`/usr/bin/time -l .venv/bin/python scripts/bench_local_models.py --repeats 1`). Twenty-eight half-second samples of `AGXAccelerator → PerformanceStatistics` in the macOS I/O Registry showed 63% median device utilization and 100% peak, against 51% immediately beforehand. Peak driver-reported system memory in use was 5,880 MiB. These GPU counters include the display compositor and other apps; they measure the whole device.

For a complete native fixture run, use `.venv/bin/freefall bench live --modes planner --planner fake:fixture --live-provider fake:demo --decider local --runs 1`. Use `--config docs/profiles/local-lmstudio.toml --planner lmstudio:google/gemma-3-4b` to exercise the real local planner. The cloud run used `--modes live --live-provider gemini-live:gemini-live-1 --planner gemini:gemini-3.1-flash-lite --stt off --decider local` with no visual grounder and the existing Keychain credential in process memory. The native capture guard checks the dummy window before cloud inference. The benchmark creates temporary FixtureApp windows. Stop any other FixtureApp benchmark before starting it.

A local read-only application pass opened dummy documents and retained only timings and fixture matches. Chrome exposed the dummy page in its AX table (45 elements, 1,912 ms cold and 543 ms warm). A separate AX press on a button in a local HTML file changed its label, which Freefall read back independently. Finder located the named dummy folder in a focused lookup. Safari and Numbers returned empty tables during the probe. Finder, TextEdit, System Settings and Notes timed out. VS Code and Mail returned no usable table for those application names. The Chrome button readback passed. The broader application tasks still need end-to-end validation. A 95% representative success rate, whole-system energy use and pointing accuracy across model quantizations remain unmeasured.

## Automated validation

On the Mac, 705 Swift tests and 199 portable Rust tests passed. The full Python run before the final Live retry change produced 5,210 passes, 45 skips and one failure. A risk-gate timing test exceeded its 10 ms limit during concurrent workloads. The final Live and session regression run passed 292 tests. Ruff and the installed development bundle's strict code-signature check passed. All 19 native benchmark harness tests passed after adding the fixture-read timeout. The full Python suite remains short of a clean pass. The fork's MSI and interactive Windows tests are pending.

## Changes in this branch

- Restored the Parakeet download using a published revision with the same pinned file sizes and SHA-256 hashes. The installed model passed actual speech inference.
- Added **LM Studio** to the Mac provider picker. Its model ID is editable. A configured network server is named in the sharing disclosure and in the per-app notes explanation. Choose **Settings → Models → LM Studio**, then **Settings → Voice → Parakeet v3** and the system voice for the tested local combination.
- The shared gate now requires an individual response to confirmation verdicts during real execution, including requests from older clients with blanket approval settings. The headless Mac client declines prompts. The interactive confirmation names the action, offers Approve and Cancel, and announces that expiry cancels it. The CLI and server apply risk checks to real execution. Ordinary commands continue through the deterministic and AX paths.
- Gemini Live repeated a completed edit after a declined Return in a real fixture session, changing “Jev” to “JevJev”. The shared engine now pauses actions after a decline until it detects fresh speech and receives a user transcript. If the model tries to act again first, the engine closes the Live stream. With the pause in place, a real Gemini run typed the intended “Jev” once and 17 attempted mutations were refused. The final close-on-retry change passed deterministic tests for both a retry and new user speech. A further cloud validation stopped before inference when the Mac desktop locked.
- **Stop Freefall** in the command box, the stop shortcut, double Escape and the companion stop control cancel the active work. The Mac app also closes an active microphone, discards an abandoned push-to-talk turn and ignores late on-device transcripts. The command-box control has an accessibility name and works without a model connection.
- The native benchmark now searches using the fixture button and runs without automatic approval. Guide diagnostics read the labels from the same drawing store the overlay renders. Local inference and transcription have zero provider fees in the benchmark cost estimate. A locked desktop exposed an unbounded AX read in the harness. The updated label reader returned without a result in 3.01 seconds on the locked Mac and reaped its child process.

## Running the two Mac installations

The released app and the first local build both used `ai.freefall.app` with different signatures. After the first permissions attempt, the local build still reported Screen Recording and Accessibility denied. The release reported both granted and microphone allowed. The development bundle now has its own name and identifier, `ai.freefall.app.development`, so it can have independent settings and permissions.

To rebuild it after `make app`, run `FREEFALL_DEVELOPMENT_APP=1 FREEFALL_SIGNING=stable app/scripts/bundle.sh`. Install `app/build/Freefall Development.app` in `~/Applications`. In System Settings → Privacy & Security select the exact development bundle for Accessibility and Screen & System Audio Recording. Enable its microphone when prompted. Quit and reopen the development app. After unlocking the desktop, open **Freefall Development → Settings → Permissions** or its onboarding permissions page. Use its Allow buttons to request each grant. If a stale development entry is already enabled, use the + button in System Settings to select the exact installed development bundle. Preserve the working release entry. At the initial development relaunch, macOS still reported Accessibility and Screen Recording off for this bundle and its microphone permission as unrequested. The separately installed release had all three grants. Compare the bundle path in `~/Library/Application Support/Freefall/readiness.json` with the one you launched.

The installed release can use the branch engine immediately. Start the local profile on port 8794 as described above, turn off **Start the brain automatically** for an externally started engine, and enter `ws://127.0.0.1:8794/v1/session` in Brain settings. The release only uses its bundled engine when starting its own local brain. In the permissioned session used here, the mode is Dry-run, the capture scope is FixtureApp and the default microphone is closed between turns. Click **Talk** to start a local turn and **Stop listening** to submit it. The command box reports what it shares. The newer **Stop Freefall** and **LM Studio** picker are features of the development app.

## Installed Mac voice trial

The installed development app subsequently completed onboarding and reported all three macOS permissions allowed. The test used Background mode with a private window named **Freefall Scroll Test**. The Gemini Live session used an existing Freefall Keychain credential. The engine ran on loopback port 8796. Only the test app was selected for capture. Live sends the selected window and microphone audio to Google.

A process-targeted wheel event initially returned success while the native scroll position stayed at 1,175 points. The macOS executor now uses a writable native vertical scrollbar when a scroll area exposes its document extent. The same test moved the position from 1,175 to 1,655.5. The existing event path remains available for other controls. The shared Live agent gained a directional page-scroll tool for a single window under the centre of a private capture. It uses the ordinary action and consent checks. An explicit spoken stop also pauses the session when Gemini returns a punctuated transcript without a final flag.

With synthesized audio streamed through Gemini Live to the native client, the page moved from 0 to 452 points. Gemini transcribed “Stop.”, Freefall reported Paused, and the target stayed at 452. A separate microphone-input trial used the installed development app. The default input was the MacBook Air microphone. Audio frames reached the engine, but playing speech through the built-in speakers did not yield a verified spoken scroll or stop.

For an independent test through the installed app's microphone input, synthesized requests were played into a per-app virtual audio device. “Scroll down” moved the real window from 452 to 904 points. “Stop” produced Paused and the position was still 904 four seconds later. An eight-page request initially finished before the stop could be recognized. Successive Live page scrolls are now spaced at least one second apart. In the paced run, the stop audio began after page two. Page three completed before recognition. Freefall paused at 1,356 points, canceled the remaining five pages and stayed there for four seconds. The MacBook Air microphone was restored afterward. A human-speaker result remains pending.

For this checkout, [start-gemini-live.command](../app/scripts/start-gemini-live.command) starts the shared engine at `ws://127.0.0.1:8796/v1/session` with the [tested profile](profiles/gemini-live.toml). It retrieves the existing Gemini credential from the login Keychain when the environment has none. Run the launcher if the external engine has stopped. On Freefall Development's command panel, turn **Live mode** on. **Stop Freefall** ends capture. The development app was left in Background mode with Private capture limited to the scroll test window. Other applications require selecting a new Private target in the app.

## Release priorities

1. Validate the physical microphone with the intended speaker, including soft speech, a mid-action correction and a stop during model inference. Test Voice Control and VoiceOver from activation through approval, refusal and emergency stop. Measure from the end of the actual utterance to the last posted input.
2. Establish success criteria with the user on dummy documents, browser search, scrolling, Mail draft editing and spreadsheet navigation. Verify final application state, retry only recoverable failures and keep strict checks on secure fields, target identity and fresh frames.
3. Add a Windows desktop voice and consent surface against the existing protocol. Cover selectable microphone, local STT, spoken replies, overlay annotations, Narrator announcements, keyboard-free activation and an independent stop. Validate Windows 10 capture and the installed Windows launcher. [Windows 10 capture report](https://github.com/walidboulanouar/freefall/issues/2538) · [Launcher report](https://github.com/walidboulanouar/freefall/issues/2555)
4. Profile late first actions by stage and repeat on an idle machine. Keep the local recognizer warm. Compare local model sizes and visual grounding only on tasks AX cannot resolve. Measure GPU use, whole-system memory pressure and battery impact alongside correctness.
5. Build the fork's MSI on Windows and install it on a clean machine. Run signed-in and elevated foreground cases, mixed-DPI capture, narrator-driven confirmation and emergency stop on a real interactive desktop. Windows desktop testing remains pending at the user's direction.

## Diagnosing a Mac voice request

In Settings → Voice, turn on **Log voice diagnostics**, then wait for
**Listening** before speaking. **Show voice log in Finder** opens the local
trace. The development installation writes
`~/Library/Logs/Freefall Development/voice.jsonl`. Logging includes
timestamps, the selected application, microphone levels, audio delivered
to the provider, recognized command categories, tool durations and native
action outcomes. Match a native command to its timing record using its ID.
A native scroll bar can also supply normalized positions before and after a
scroll. Other applications may only acknowledge that an input was posted.

Full recognized words are a separate opt-in. The file is owner-readable
and owner-writable, rotates at approximately 1 MiB and retains one previous
file. Audio recordings and screenshots are excluded from this log.

## Mac settings and runtime audit, 20 December 2026

The signed development installation used the native Swift client, a Python
engine started and authenticated by that client on loopback, and private
capture of Google Chrome for Testing. The client reported Accessibility,
Microphone and Screen Recording granted after replacement of the bundle.
The regular installation had its own Settings window open during testing.
The development command box now has one Settings button. Settings → General
contains **Allow Drive mode** beside **Input mode**. **Done** closes Settings.
The development client successfully connected in Drive and was returned to
Background for the browser trial.

| Stage | What ran on this Mac | Check |
| --- | --- | --- |
| Hands-free microphone and recognition | Native 24 kHz microphone capture and Gemini Live | The original preferred Live model returned a quota error on multiple connections. The saved development preference now picks `gemini-live:gemini-4-live`. It accepted audio and returned recognized requests and tool calls. |
| Planner | `gemini:gemini-3.1-flash-lite` | The app-owned engine reported this planner. Its Freefall adapter returned the requested marker in 1.31 s. Simple Live actions use the Live tool path directly. |
| Visual target lookup | macOS Accessibility first, with Gemini vision as a fallback | On two synthetic screenshots, the standard Gemini planner put both coordinates inside the target. The previous computer-use grounder missed both in that run. The app-managed default for this planner now uses the tested adapter. An explicit grounder selection takes precedence. |
| Push-to-talk | Downloaded Parakeet v3, selected automatically when hosted STT lacks its key | The installed app's Talk-button trial logged `parakeet:v3` and 3,146 ms for transcription on a cold request. The resulting browser scroll moved the page. Whisper Small also transcribed the same clip independently. |
| Local vision and alternate models | LM Studio serving Gemma 3 4B on loopback | Gemma identified a red test image. Its visual grounding result was the image center on both displaced-target tests. Qwen 3.5 0.8B was present in LM Studio's library. Canary Flash and Whisper Turbo were absent. These alternatives were outside the active Live path. |
| Safety and input | Local safety checker, native AX, and process-targeted keyboard events | Logs exposed confirmations, timeouts and the native execution route. The optional Dexter pointer was unconfigured. |
| Spoken replies | macOS system voice selected in Settings | Spoken reply playback varies with the separate Live voice option. Intelligibility and speaker-to-microphone echo remain unmeasured. |

### Installed browser checks

The end-to-end trial played synthesized speech into the installed app's selected
audio input. An independent observer read the disposable page's offset, form
values, tab visibility and history. The system microphone was restored for
the human trial. Timings below run from the start of test audio to the first
observed effect and include the words themselves.

| Request | Independent observation |
| --- | --- |
| Scroll down, then scroll up | Offset changed 0 → 517 → 0 pixels. One native command ran per utterance. First effects took 2.25 s and 2.51 s. |
| Click the Count button once | Counter advanced 2 → 3. Native Accessibility focus followed by a process-targeted Space activated the browser button. |
| Focus a field and type | The named field received focus. One trial inserted “blue sky.” Another request to type “purple kite” expired at confirmation and inserted nothing. Unattended typing is therefore conditional. |
| Click Details, then go back | The URL gained the test fragment. On the navigation retest, Back removed the fragment and restored offset 1,518 → 517. |
| Open a new tab, then switch back | Tab count increased by one and the original page became visible again. |
| Spoken Stop | Freefall reported Paused and kept Live listening for another request. |
| Stop Freefall button | The client closed the microphone and ended Live. |

The synthetic trials are repeatable checks of the installed audio-to-action
path. Recognition accuracy across speakers, website coverage, and comparative
performance require separate measurements. Interactive
Windows testing and packaging of this branch remain pending.
