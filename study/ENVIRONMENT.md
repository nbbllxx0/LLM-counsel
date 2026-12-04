# Environment probes

## GPT-only amendment checks

- `Get-Command` found the required Python 3.11.5 interpreter and no `rg`. PowerShell supplied workspace discovery.
- The workspace Codex executable reported 0.170.0 and an active ChatGPT login. Its bundled catalog listed the exact three required slugs at low reasoning effort.
- The local solver import reported OpenSeesPy 3.7.0. The scheduled validation passed the public beam and portal anchors and analytical cantilever checks.
- A loopback-only fake provider timed out at the initial startup allowance. With a 90-second allowance it captured each exact slug and empty regular and embedded tool lists. It made zero hosted calls.
- Three hosted configuration checks returned valid ABSTAINs from distinct ephemeral sessions. Codex exec returned session and usage telemetry, while the bundled catalog supplied the reported slugs.
- The dry run showed zero CPU readings for several short development units. Whole-run caps use the measured totals, and the ledger records local stage excesses at the workstation CPU clock resolution.
- The recorded approval from the withdrawn collection does not bind the amended freeze. The amended full command stopped before any held-out launch.

## Earlier baseline checks

- The prescribed Python executable imported OpenSeesPy 3.7.0 and passed the published portal, beam and cantilever checks. The pinned Codex CLI 0.170.0 reported an active ChatGPT login and Claude Code reported 2.1.312. The three fresh model-identifier probes succeeded before the scheduled development calls.
- A zero-call Windows CPU probe ran a 0.250-second busy loop through the virtual environment's Python redirector and the base interpreter. The immediate child recorded 0.016 CPU seconds through the redirector and 0.281 with the base interpreter. For dry-run scoring the isolated interpreter's own ledger measured the work directly. Replay and CLI CPU totals are scoped to the processes the harness measures and can omit descendants.
- The configured full command rejected the missing approval, and a second preflight rejected the archived approval's different freeze hash. Neither created a live directory or attempted a hosted call.

- Workspace inventory and Git status found an empty baseline and an empty shared directory. Unrelated modifications in the parent repository were outside this implementation.
- `Get-Command` found Python 3.11.5 at `C:\AI\Auto-V3\.venv\Scripts\python.exe` and no `rg`. File discovery used PowerShell.
- `importlib.util.find_spec` found no installed OpenSeesPy. The Windows 3.7.0.3 wheel listed `python312.dll` despite its Python 3.11 wrapper. The workspace-local OpenSeesPy and OpenSeesPyWin 3.7.0.1 wheels imported, built a 2D model, and solved the published fixtures using the required interpreter. The reported engine version is 3.7.0.
- Direct PowerShell and curl source downloads failed TLS initialization. The connected search tool retrieved the published portal inputs and the Illinois beam closed-form equations, which were used for numerical anchor checks.
- `wsl --list --quiet` reported access denied. Docker had no reachable Linux Engine pipe. Native Windows Python provides the study solver and measurement path. No GPU is required or used.
- `codex --version`, `codex login status`, and the debug model catalog returned Codex CLI 0.165.0, a ChatGPT login, and the requested `gpt-6-astra` and `gpt-6-sol` identifiers. The bounded scheduled GPT-6 Astra producer attempt exited before emitting a session ID with `failed to initialize in-process app-server client: Access is denied (os error 5)`. The stdio app-server initialization, including with workspace-local state and an unelevated Windows sandbox setting, also returned access denied. The available subscription login could not start a hosted session in this managed environment.
- `claude --version`, `claude auth status`, and help detected Claude Code 2.1.312, a signed-in subscription, and flags for empty built-in tools, strict MCP configuration, and no session persistence. The live schedule halted before a Claude slot, so hosted Claude execution remains unverified.
- A loopback-only Codex tool-catalog probe with a dummy provider and inert credential captured an empty top-level tool catalog and the intended prompt marker. It sent zero hosted requests. The actual subscription session never initialized, so hosted isolation and HTTP output-limit behavior remain unverified.
- OpenSeesPy worker tests used isolated Python processes and an empty working directory. Their input contained only the brief and submitted scalar. Fresh solves on the eight development packets produced the expected six matches and two discrepancies. A separate malformed-brief check exercised the nonzero-return failure route.
- Windows `GetProcessTimes` returned child-process CPU times. A busy-loop probe observed 15.625 ms CPU ticks even though Python exposes 100 ns nominal resolution. The ledger retains observed values, including zero for sub-tick operations, and planned CPU caps use one observed tick as the floor before multiplying by 1.5.

## Live retry on 2026-11-18

- `codex --version`, `codex login status`, the model catalog and two ledgered probes confirmed that Codex 0.165.0 could start fresh ChatGPT sessions, whose inference turns rejected both pinned GPT-6.2 identifiers. The previous Windows startup denial did not recur.
- `claude --version` and a ledgered fresh probe confirmed Claude Code 2.1.312 and a successful response whose `modelUsage` identified `claude-opus-5-5`.
- Neither Node.js nor npm was on PATH. Python retrieved OpenAI's Windows Codex 0.170.0 release archive, verified SHA-256 `6ff4b22c63645ffd83aed9b722cbb0b9e5b79dc6e8916f50e362b3015fb327a9` against the release asset metadata, and extracted it within the workspace. `--version`, `login status` and `debug models` confirmed the version, the existing ChatGPT sign-in and both pinned model slugs. System installation, PATH and credentials were unchanged. [OpenAI Docs](https://learn.chatgpt.com/docs/changelog)
- Loopback probes on Codex 0.169.1 and 0.170.0 detected bundled tool definitions carried in `additional_tools` even with an empty top-level tool list. On 0.170.0, a catalog derived from its bundled metadata with tool capabilities disabled, plus explicit CLI tool disables, removed both forms of tool exposure. The zero-subscription-call loopback check verified the exact requested slugs and the inert prompt marker for both models.
- The three fresh verification calls with the final CLI configuration returned responses. Codex 0.170.0 exposes the two identifiers in its catalog, while its per-turn JSON exposes the session ID, output and usage without an independently echoed model identifier. Claude's successful per-call record echoed the exact requested identifier.


## Budget-only recalibration probes

- The frozen-source hashes and installed Python, OpenSees, Codex and Claude versions matched the sealed development freeze before calibration. The required workspace-local Codex executable remained available.
- A throwaway Windows Job Object probe assigned the profiling process to a job and launched a Python child that launched a CPU-bound grandchild. The job recorded five processes, one active process after exit and 0.34375 CPU seconds, including the grandchild's 0.25 CPU seconds. Calibration uses process-tree accounting to include CLI and replay descendants.
- A zero-call preflight reconstructed the 20 planned prompts and matched all 20 saved development prompt hashes. Beam prompts preserved the frozen serialization order of numeric node IDs.

## Held-out startup checks

- The latest approved launch passed the pinned environment check and measured 1.614 ms for its first OpenSees portal solve against a 0.839 ms cap. A 72-process, zero-call development probe also registered production-solve and corpus-preparation cap breaches, so the budget candidate uses the measured cold development maxima with the same 1.5 multiplier. [Cold-process probe](runs/dev-cold-corpus-probe/summary.json)

- A 24-process public-anchor probe compared 12 OpenSees version-only starts with 12 starts after the six development anchor validations. The portal solve exceeded the frozen cap in every version-only process and in no validated process. The approved collection was relaunched after the same public validation, with the frozen timings and code intact. [Probe](runs/diagnostic-startup-cost.json)
- The first hosted Astra producer then timed out after recording a fresh session and used 15.125 local CPU seconds. The first development verification used 17.484 CPU seconds, while four subsequent producer measurements used at most 0.484. The existing per-producer allowance applies to the later measurements and was insufficient for the first call in held-out collection. [Held-out ledger](runs/full-stopped-producer-cap-2026-11-18/ledger.jsonl) ? [Development ledger](runs/dev/ledger.jsonl)

- The final floor-adjusted freeze passed the pinned executable and solver checks. The workstation completed the 144 scheduled combination solves and 24 producer CLI calls within the caps before the clean-reference gate stopped collection. [Run audit](runs/full/gate_failure_audit.json)

## Zero-call baseline recovery

- The configured Python interpreter loaded and verified the saved freeze, dry-run records, plans and manifests. The saved Windows authorization path resolved to the pinned freeze, and the stored CLI session IDs and reviewer-prompt hashes were sufficient to verify the schedule without starting any model or solver process.

## Tier 2 probes

- The configured Python interpreter loaded the workspace-local OpenSeesPy 3.7.0 installation. The Python, Codex 0.170.0 and Claude Code 2.1.312 versions matched the preserved Tier 1 freeze, so the scheduled calibration reused the same adapters.
- Zero-inference CLI sign-in checks returned active ChatGPT and Claude sessions. The calibration then reproduced the pinned tool-disabled Codex catalog hash and returned 36 distinct session IDs and complete token telemetry.
- Zero-call engineering probes on scratch specifications checked prismatic element interpolation and exercised the independent labeler and all three recipes before the development method seal. No held-out seed or model verdict entered those probes.
- A read-only prompt reconstruction exposed numeric-versus-string sorting of saved beam tags. Restoring integer tags recovered every original prompt hash and supplied a canonical fixture-identity check across tiers.

- The configured Python interpreter reported Python 3.11.5, OpenSeesPy 3.7.0, the pinned workspace Codex CLI 0.170.0 and Claude Code 2.1.312. The calibration 2 preflight used saved packets and the standard library and started zero subscription calls or solver runs. All 12 preserved wrong-combination packets exposed the donor responses at both checked precisions, so the amended cue gate cannot qualify that recipe. [Preflight status](tier2/calibration2/cue_preflight_status.json)

## Tier 2 calibration 2 checks

- The configured Python interpreter reported version 3.11.5 and loaded OpenSeesPy 3.7.0 from the workspace dependency directory. The preserved adapter resolved Codex 0.170.0 and Claude Code 2.1.312. Zero-inference CLI authentication status commands exited successfully for both adapters.
- A zero-solve development probe evaluated the beam and portal load templates using element end-action algebra over both service and alternate orientations. It used no subscription calls, combination solves or replay. The calibration candidate was subsequently checked with two numerical implementations. [Template probe](tier2/calibration2/template_probe.json)
- The calibration command compiled and loaded the amended entry point in its separate working directory. The first eligible candidate used 36 production and 36 independent reference solves and passed the engineering gate before the first reviewer call. [Seed attempts](tier2/calibration2/runs/dev/seed_search.jsonl)

- Both configured full commands verified the saved freezes and exited at the missing approval prerequisite before creating a live output directory or starting a hosted call.


## Approved held-out preflight

- The prescribed Python interpreter reported 3.11.5, OpenSeesPy 3.7.0 and the workspace-pinned Codex CLI 0.170.0. The saved method, dry-run and plan digests verified against the two amended freezes, allowing the approved schedules to start.
- In the first Tier 1 live producer process, the Windows child-process measurement was 16.09375 CPU seconds and the call timed out. The binding producer CPU cap was 0.796875 seconds, so the runner stopped before review.

- Tier 2 completed the first cold producer call within its separate cap, with 16 local CPU seconds measured. During review, the Astra slot that stopped the run used 0.609375 local CPU seconds against its 0.5859375-second cap. The run totals remained within their approved limits.

## Operator recovery checks

- Rechecked the pinned Codex CLI 0.170.0, active ChatGPT login, Python 3.11.5, and OpenSeesPy 3.7.0 without hosted inference. Both original freeze digests verified before applying the cap amendment.
- Reconstructed the frozen prompts for the 24 saved Tier 2 trials. All 96 reviewer prompt hashes matched. The successful saved live replay receipts matched the identical-input dry receipts. The interrupted Astra attempt had a ledger row and session ID but no raw response on disk.
- Exercised a synthetic timeout followed by a successful retry against the amended ledger. It recorded two physical attempts for the same scheduled slot, preserved the one-call budget for the next slot, and made zero hosted calls. The fresh Tier 1 producer subsequently completed under the amended cap.

- Before resuming Tier 2, checked that Windows had no active collection runner. The saved logical calls and physical attempts reconciled exactly, all 16 authorized Terra redispatches were present, and every recorded session ID was distinct. The frozen schedule identified 72 remaining review slots, with the next receipt and its solve cost already persisted.
