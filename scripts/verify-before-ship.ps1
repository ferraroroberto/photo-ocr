# Pre-ship verification gate.
#
# Runs the full validation pipeline locally before a webapp-touching
# change is declared "done": byte-compile, the static ratchet and the other ratchets, the non-e2e pytest suite,
# then the Playwright e2e suite (Chromium + WebKit/iPhone projections)
# against a disposable webapp the script boots itself on a free port. The e2e
# leg is routed on the branch diff by scripts/classify_e2e.py (skip / static
# slice / full; any doubt runs full) -- see the e2e routing block below.
#
# Usage:
#   powershell.exe -File scripts/verify-before-ship.ps1   # Windows PowerShell 5.1 (agent-facing default)
#   C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -File scripts/verify-before-ship.ps1   # absolute path: the bare pwsh on PATH is a 0-byte stub
#
# A tray on :8444 may be running or not — autoboot picks a free port for
# its own disposable webapp and never touches the running tray. The
# disposable server is torn down by the e2e fixture, so the script is
# re-runnable with no manual cleanup. Exits non-zero on the first
# failure with the offending output left visible.
#
# Verdict line: the last stdout line is `GATE-RESULT: PASS` or `GATE-RESULT: FAIL`
# on every path that can still run code. Never pipe the gate when its exit code
# matters (a pipeline reports its last command's status, so `... | tail -40`
# turns a red run green); a caller that cannot avoid a pipe asserts on that line.
# A run with no such line is not a pass.

$ErrorActionPreference = "Stop"
$sw = [System.Diagnostics.Stopwatch]::StartNew()

# gate-verdict:begin
# The verdict is the last stdout line of every path that can still run code. A
# terminating error under the "Stop" preference above would otherwise print to
# stderr only and exit 1, leaving a piped caller an empty, apparently clean run,
# so the trap reports it on stdout first. Exit codes stay 0 (pass) and 1 (fail).
function Write-GateResult($verdict) {
    Write-Host "GATE-RESULT: $verdict"
}

function Complete-Gate([int]$Code) {
    Write-GateResult $(if ($Code -eq 0) { "PASS" } else { "FAIL" })
    exit $Code
}

trap {
    Write-Host ""
    Write-Host "[FAIL] the gate aborted on an unhandled error:" -ForegroundColor Red
    Write-Host ("       {0}" -f $_.Exception.Message) -ForegroundColor Red
    Complete-Gate 1
}

function Fail($message) {
    Write-Host ""
    Write-Host "[X] $message" -ForegroundColor Red
    Write-Host ("Failed after {0:n1}s." -f $sw.Elapsed.TotalSeconds) -ForegroundColor Red
    Complete-Gate 1
}
# gate-verdict:end

$repoRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repoRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $python)) {
    Fail ".venv missing -- run setup.bat first."
}

Push-Location $repoRoot

. (Join-Path $PSScriptRoot "box_lock_gate.ps1"); Enter-BoxLockGate
try {
    Write-Host "==> byte-compile (app, src, tests)..." -ForegroundColor Cyan
    & $python -m compileall -q app src tests
    if ($LASTEXITCODE -ne 0) { Fail "byte-compile failed." }

    # Static ratchet: fails on a duplicate block or unused import/variable that
    # is not in .static-ratchet-baseline.json. The wrapper maps every non-zero
    # exit, exit 3 (a detector could not run) included, to a failure -- never a
    # skip. It reads the whole tree, so it is not path-routed.
    Write-Host "==> static ratchet..." -ForegroundColor Cyan
    & $python -m scripts.static_ratchet_gate
    if ($LASTEXITCODE -ne 0) { Fail "static ratchet failed (new finding, or a detector could not run)." }

    # Docs ratchet: fails when the root README grows or a README/docs page gains an
    # issue reference, dated heading or changelog heading beyond
    # .docs-ratchet-baseline.json. The wrapper maps every non-zero exit, exit 3 (a doc
    # could not be read) included, to a failure -- never a skip. It counts the whole
    # tree, so it is not path-routed.
    Write-Host "==> docs ratchet..." -ForegroundColor Cyan
    & $python -m scripts.docs_ratchet_gate
    if ($LASTEXITCODE -ne 0) { Fail "docs ratchet failed (README grew, a new history marker, or a doc could not be read)." }

    # Structure ratchet: fails on a file, function or directory over its limit, a
    # src/ module importing app/, or a root folder outside the declared shape, beyond
    # .structure-ratchet-baseline.json. Exit 3 (a file could not be measured, or an
    # unknown shape) is its own failure, never a pass or a skip. It reads the whole
    # tree, so it is not path-routed.
    Write-Host "==> structure ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.structure_ratchet
    $structureExit = $LASTEXITCODE
    if ($structureExit -eq 3) { Fail "structure ratchet NOT CONFIRMED (a file could not be measured, or the shape is unknown)." }
    if ($structureExit -ne 0) { Fail "structure ratchet failed (a new or grown offender, a root folder outside the shape, or a bad table or baseline)." }

    # Conventions ratchet: fails when a file's hit count for an enabled rule (no-window,
    # logging-not-print, no-drive-path) rises above .conventions-ratchet-baseline.json.
    # Exit 3 (git unusable, or a .py file that cannot be read or parsed) is its own
    # failure, never a pass or a skip. It reads the whole tree, so it is not path-routed.
    Write-Host "==> conventions ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.conventions_ratchet
    $conventionsExit = $LASTEXITCODE
    if ($conventionsExit -eq 3) { Fail "conventions ratchet NOT CONFIRMED (git unusable, or a .py file could not be read or parsed)." }
    if ($conventionsExit -ne 0) { Fail "conventions ratchet failed (a rule count rose, or a bad table or baseline)." }

    # Comment ratchet: fails when a file's count of #NNN issue references inside
    # product-code comments rises above .comment-ratchet-baseline.json. Exit 3 (git
    # unusable, or a file that cannot be scanned) is its own failure, never a pass or a
    # skip. It reads the whole tree, so it is not path-routed.
    Write-Host "==> comment ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.comment_ratchet
    $commentExit = $LASTEXITCODE
    if ($commentExit -eq 3) { Fail "comment ratchet NOT CONFIRMED (git unusable, or a file could not be scanned)." }
    if ($commentExit -ne 0) { Fail "comment ratchet failed (an issue reference was added to a comment, or a bad table or baseline)." }

    # Instruction ratchet: fails when a file's count for a lint-tier prompt-audit rule
    # rises above .instruction-ratchet-baseline.json, or an instruction file passes its
    # size cap. Exit 3 (git unusable, or a file that cannot be read) is its own failure,
    # never a pass or a skip. A reader of CLAUDE.md depends on AGENTS.md, so it is not
    # path-routed.
    Write-Host "==> instruction ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.instruction_ratchet
    $instructionExit = $LASTEXITCODE
    if ($instructionExit -eq 3) { Fail "instruction ratchet NOT CONFIRMED (git unusable, or an instruction file could not be read)." }
    if ($instructionExit -ne 0) { Fail "instruction ratchet failed (a rule count rose, a file passed its size cap, or a bad table or baseline)." }

    # Doc refs ratchet: fails on a dangling repo path, python -m module, link or loopback
    # port in README.md, CLAUDE.md or docs/ that .doc-refs-ratchet-baseline.json does not
    # record. Exit 3 (git unusable, a doc that is not UTF-8, an unclosed fence) is its own
    # failure, never a pass or a skip. A code change can strand a doc reference without
    # touching the doc, so it is not path-routed.
    Write-Host "==> doc refs ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.doc_refs_ratchet
    $docRefsExit = $LASTEXITCODE
    if ($docRefsExit -eq 3) { Fail "doc refs ratchet NOT CONFIRMED (git unusable, or a doc could not be read)." }
    if ($docRefsExit -ne 0) { Fail "doc refs ratchet failed (a doc names a path, module or port that does not exist, or a bad table or baseline)." }

    # Dead code ratchet: fails on a Python function, class or variable in app/ or src/ that
    # nothing names and .dead-code-ratchet-baseline.json does not record. Exit 3 (git
    # unusable, or a .py file that cannot be read or parsed) is its own failure, never a
    # pass or a skip. Deleting the last caller in one file strands a definition in another,
    # so it is not path-routed.
    Write-Host "==> dead code ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.dead_code_ratchet
    $deadCodeExit = $LASTEXITCODE
    if ($deadCodeExit -eq 3) { Fail "dead code ratchet NOT CONFIRMED (git unusable, or a .py file could not be read or parsed)." }
    if ($deadCodeExit -ne 0) { Fail "dead code ratchet failed (a definition nothing names, or a bad table or baseline)." }

    # Runtime write ratchet: fails when a file's count of write targets resolving under a
    # code folder rises above .runtime-write-ratchet-baseline.json. Exit 3 (a new target it
    # cannot resolve, git unusable, a .py file that cannot be parsed) is its own failure,
    # never a pass or a skip. It reads the whole tree, so it is not path-routed.
    Write-Host "==> runtime write ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.runtime_write_ratchet
    $runtimeWriteExit = $LASTEXITCODE
    if ($runtimeWriteExit -eq 3) { Fail "runtime write ratchet NOT CONFIRMED (a new write target could not be resolved, or a .py file could not be read)." }
    if ($runtimeWriteExit -ne 0) { Fail "runtime write ratchet failed (a write under a code folder was added, or a bad table or baseline)." }

    # Usage track ratchet: fails when a file's count of controls with no constant tracking id,
    # sheets with no data-track-view or built ids rises above .usage-track-ratchet-baseline.json,
    # or the app does not reach its usage log. Exit 3 (a file that cannot be read, or JS that
    # never closes) is its own failure, never a pass or a skip. It reads the whole tree, so it is
    # not path-routed.
    Write-Host "==> usage track ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.usage_track_ratchet
    $usageTrackExit = $LASTEXITCODE
    if ($usageTrackExit -eq 3) { Fail "usage track ratchet NOT CONFIRMED (a file could not be read, or JS never closes)." }
    if ($usageTrackExit -ne 0) { Fail "usage track ratchet failed (an untracked control or sheet, a built id, the usage log not wired, or a bad table or baseline)." }

    # UX surface ratchet: fails when the web UI gains a surface root with no constant data-surface id,
    # an id with no entry in docs/ux-surfaces.yaml, a map entry no element carries, one id on two
    # surfaces, a link to no entry, a map that cannot be rendered, or a committed
    # docs/ux-surface-map.md page (generated on demand, never committed), beyond
    # .ux-surface-ratchet-baseline.json. Exit 3 (a file that cannot be read, or JS that never
    # closes) is its own failure, never a pass or a skip. It reads the whole tree, so it is not
    # path-routed.
    Write-Host "==> ux surface ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.ux_surface_ratchet
    $uxSurfaceExit = $LASTEXITCODE
    if ($uxSurfaceExit -eq 3) { Fail "ux surface ratchet NOT CONFIRMED (a file could not be read, or JS never closes)." }
    if ($uxSurfaceExit -ne 0) { Fail "ux surface ratchet failed (a surface root with no id, an id and a map entry that disagree, a map that cannot be rendered, a committed generated page, or a bad table or baseline)." }

    # Design lint: a new design-system contract finding, or a vendored UI file edited here, fails the ship; exit 3 (not confirmed) fails too.
    Write-Host "==> design lint ratchet (design contracts, vendored bytes)..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.design_lint_ratchet
    if ($LASTEXITCODE -ne 0) { Fail "design lint ratchet failed or was NOT CONFIRMED." }

    # Request budget ratchet: fails when a file's count of fixed-rate polls that reach the server,
    # polls under the 2 s floor, fast or unfixed server loops, directory scans in request
    # handlers, default-pool submissions or a missing timing middleware rises above
    # .request-budget-ratchet-baseline.json. Exit 3 (a file that cannot be read, JS that never
    # closes, Python that does not parse) is its own failure, never a pass or a skip. It reads
    # the whole tree, so it is not path-routed.
    Write-Host "==> request budget ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.request_budget_ratchet
    $requestBudgetExit = $LASTEXITCODE
    if ($requestBudgetExit -eq 3) { Fail "request budget ratchet NOT CONFIRMED (a file could not be read or parsed, or JS never closes)." }
    if ($requestBudgetExit -ne 0) { Fail "request budget ratchet failed (a poll, loop, scan or pool use was added, or a bad table or baseline)." }

    # Windows-only ratchet: fails when a test module gains a test that touches a Windows-only
    # API (module, attribute, environment variable, planted .exe lookup) without the
    # windows_only marker the Mac nightly deselects, beyond .windows-only-ratchet-baseline.json.
    # Exit 3 (git unusable, a test module that cannot be read or parsed) is its own failure,
    # never a pass or a skip. It reads every test module, so it is not path-routed.
    Write-Host "==> windows-only ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.windows_only_ratchet
    $windowsOnlyExit = $LASTEXITCODE
    if ($windowsOnlyExit -eq 3) { Fail "windows-only ratchet NOT CONFIRMED (git unusable, or a test module could not be read or parsed)." }
    if ($windowsOnlyExit -ne 0) { Fail "windows-only ratchet failed (a test needing Windows lacks the windows_only marker, or a bad table or baseline)." }

    # Probe fake ratchet: fails when a declared process or port probe has no test that fakes each
    # platform beyond .ratchets/probe-fake.json, or the branch changes a probe with no change to
    # such a test. Exit 3 (git unusable, no merge base with origin/main, a file that cannot be read
    # or parsed) is its own failure, never a pass or a skip. A probe change is judged against the
    # whole tree's tests, so it is not path-routed.
    Write-Host "==> probe fake ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.probe_fake_ratchet
    $probeFakeExit = $LASTEXITCODE
    if ($probeFakeExit -eq 3) { Fail "probe fake ratchet NOT CONFIRMED (git unusable, no merge base, or a file could not be read or parsed)." }
    if ($probeFakeExit -ne 0) { Fail "probe fake ratchet failed (a probe lacks a per-platform fake test, or a bad table or baseline)." }

    # Port host ratchet: fails when a script or code file gains a port or machine-local host
    # literal outside the config resolvers, beyond .ratchets/port-host.json. Exit 3 (git
    # unusable, or a file that cannot be read or parsed) is its own failure, never a pass.
    Write-Host "==> port host ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.port_host_ratchet
    $portHostExit = $LASTEXITCODE
    if ($portHostExit -eq 3) { Fail "port host ratchet NOT CONFIRMED (git unusable, or a file could not be read or parsed)." }
    if ($portHostExit -ne 0) { Fail "port host ratchet failed (a port or host literal was added, or a bad table or baseline)." }

    # Clean tree ratchet: boots a disposable webapp (scripts/start_smoke.py) and fails when that
    # changes `git status` beyond .ratchets/clean-tree.json. Exit 3 (the smoke did not boot, or
    # the tree could not be read) is its own failure, never a pass.
    Write-Host "==> clean tree ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.clean_tree_ratchet
    $cleanTreeExit = $LASTEXITCODE
    if ($cleanTreeExit -eq 3) { Fail "clean tree ratchet NOT CONFIRMED (the start smoke or git status could not be observed)." }
    if ($cleanTreeExit -ne 0) { Fail "clean tree ratchet failed (the start smoke wrote into the work tree, or a bad table or baseline)." }

    Write-Host "==> glossary ratchet (no new use of an avoided word)..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.glossary_ratchet
    if ($LASTEXITCODE -ne 0) { Fail "glossary ratchet failed or was NOT CONFIRMED." }

    # Personal data ratchet: fails when a tracked file's count of local paths, personal emails,
    # handle defaults or term-list words rises above .ratchets/personal-data.json. The output names
    # file, line and rule, never the matched text. Exit 3 (no term list, git unusable, or a file that
    # cannot be read) is its own failure, never a pass or a skip. It reads the whole tree, so it is
    # not path-routed.
    Write-Host "==> personal data ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.personal_data_ratchet
    $personalDataExit = $LASTEXITCODE
    if ($personalDataExit -eq 3) { Fail "personal data ratchet NOT CONFIRMED (a term rule had no term list, git unusable, or a file could not be read)." }
    if ($personalDataExit -ne 0) { Fail "personal data ratchet failed (a count rose, or a bad table, term list or baseline)." }

    # Opt-in via .fleet.toml [security_ratchet]. Maintained scanners (ruff bandit codes, Semgrep,
    # pip-audit, gitleaks) keyed into one baseline: exit 1 is a new High finding, or a new finding in a touched
    # file; exit 3 is "not confirmed" (a listed scanner missing or silent). Both fail.
    Write-Host "==> security ratchet..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.security_ratchet
    if ($LASTEXITCODE -eq 3) { Fail "security ratchet NOT CONFIRMED (exit 3) -- a listed scanner is not installed or did not answer." }
    if ($LASTEXITCODE -ne 0) { Fail "security ratchet failed (see findings above)." }

    # Runtime write probe, first half: what already sits untracked or ignored under the
    # code folders, so the probe after the test runs names only what they wrote.
    $runtimeSnapshot = Join-Path ([IO.Path]::GetTempPath()) "runtime-write-snapshot-$PID.json"
    Write-Host "==> runtime write probe (snapshot)..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.runtime_write_ratchet --snapshot $runtimeSnapshot
    if ($LASTEXITCODE -ne 0) { Fail "runtime write probe could not take its snapshot (exit $LASTEXITCODE)." }

    Write-Host "==> pytest (non-e2e)..." -ForegroundColor Cyan
    & $python -m pytest -q --ignore=tests/e2e
    if ($LASTEXITCODE -ne 0) { Fail "non-e2e pytest suite failed." }

    # ------------------------------------------------------------ e2e routing
    # Diff-proportionate e2e: scripts/classify_e2e.py (vendored, rules
    # in .fleet.toml [e2e]) maps this branch's changed files vs origin/main to
    # a tier. skip -> no browser suite, with the tier and reason printed;
    # static -> the declared smoke slice; full -> the whole suite, as before.
    # Anything the gate cannot positively read as skip/static/full -- a
    # classifier that errors or prints no tier, an unknown tier -- runs the
    # full suite and says why: uncertainty never narrows. On CI the full
    # suite always runs.
    $tier = "full"
    $e2eTarget = "tests/e2e"
    $e2eBrowsers = @("chromium", "webkit")
    $routeNote = ""
    $reason = ""
    if ($env:CI -eq "true") {
        $routeNote = "CI always runs the full e2e suite"
    }
    else {
        $kv = @{}
        $classifyError = ""
        try {
            $classifyOut = & $python (Join-Path $repoRoot "scripts\classify_e2e.py")
            if ($LASTEXITCODE -ne 0) {
                $classifyError = "classify_e2e.py exited $LASTEXITCODE"
            }
            else {
                foreach ($line in $classifyOut) {
                    if ($line -match '^(E2E_[A-Z_]+)=(.*)$') { $kv[$Matches[1]] = $Matches[2] }
                }
            }
        }
        catch {
            $classifyError = "classify_e2e.py could not run: $($_.Exception.Message)"
        }
        if ($classifyError) {
            $routeNote = "e2e classifier error ($classifyError) -- running the full suite (fail-safe)"
        }
        elseif (-not $kv.ContainsKey("E2E_TIER") -or -not $kv["E2E_TIER"]) {
            $routeNote = "e2e classifier printed no E2E_TIER -- running the full suite (fail-safe)"
        }
        else {
            $reason = $kv["E2E_REASON"]
            switch ($kv["E2E_TIER"]) {
                "skip" { $tier = "skip" }
                "full" { }
                "static" {
                    if ($kv["E2E_PYTEST_TARGET"]) {
                        $tier = "static"
                        $e2eTarget = $kv["E2E_PYTEST_TARGET"]
                        $slice = @($kv["E2E_BROWSERS"] -split "," | Where-Object { $_ })
                        if ($slice.Count -gt 0) { $e2eBrowsers = $slice }
                    }
                    else {
                        $routeNote = "e2e classifier gave a static tier with no target -- running the full suite (fail-safe)"
                    }
                }
                default {
                    $routeNote = "e2e classifier returned unknown tier '$($kv["E2E_TIER"])' -- running the full suite (fail-safe)"
                }
            }
        }
    }

    if ($tier -eq "skip") {
        Write-Host "==> pytest e2e: SKIPPED (tier=skip) -- no browser surface in this diff" -ForegroundColor Yellow
        Write-Host "    reason: $reason" -ForegroundColor DarkGray
    }
    else {
        $label = if ($tier -eq "static") { "static slice $e2eTarget" } else { "full suite" }
        Write-Host "==> pytest e2e ($label; $($e2eBrowsers -join ' + '), auto-booted)..." -ForegroundColor Cyan
        if ($routeNote) { Write-Host "    $routeNote" -ForegroundColor Yellow }
        elseif ($reason) { Write-Host "    tier=$tier reason: $reason" -ForegroundColor DarkGray }
        $e2eArgs = @($e2eTarget -split "\s+" | Where-Object { $_ })
        foreach ($b in $e2eBrowsers) { $e2eArgs += @("--browser", $b) }
        $e2eArgs += @("-q", "--junitxml=webapp/e2e-junit.xml")
        # The full suite runs on 4 pytest-xdist workers, each with its own throwaway
        # webapp. A red that shows only under workers is shared state, not a flake.
        # The static slice is too small to repay 4 boots.
        if ($tier -eq "full") { $e2eArgs += @("-n", "4") }
        $env:PHOTO_OCR_E2E_AUTOBOOT = "1"
        try {
            & $python -m pytest @e2eArgs
            $e2eExit = $LASTEXITCODE
        }
        finally {
            Remove-Item Env:\PHOTO_OCR_E2E_AUTOBOOT -ErrorAction SilentlyContinue
        }
        if ($e2eExit -ne 0) { Fail "Playwright e2e suite failed." }

        # webkit-budget:begin
        if ($tier -eq "static") {
            Write-Host "[SKIP] request budget on webkit - an inert-asset diff runs only the smoke target" -ForegroundColor DarkGray
        }
        elseif ($e2eBrowsers -contains "webkit") {
            Write-Host "[SKIP] request budget on webkit - the e2e suite above ran it on WebKit already" -ForegroundColor DarkGray
        }
        else {
            # The Mac nightly runs the request-budget tests on WebKit, so a browser leg
            # without WebKit still has to run them there. 0 passed; 4 (WebKit not
            # installed) and 5 (the repo has no budget test) are "not run", printed as
            # such and never as a pass; anything else, 3 (not confirmed) included, fails
            # the gate.
            Write-Host "==> request budget on webkit..." -ForegroundColor Cyan
            $env:PHOTO_OCR_E2E_AUTOBOOT = "1"
            try {
                & $python "scripts/tools/webkit_budget_check.py"
                $webkitBudget = $LASTEXITCODE
            }
            finally {
                Remove-Item Env:\PHOTO_OCR_E2E_AUTOBOOT -ErrorAction SilentlyContinue
            }
            if ($webkitBudget -eq 4) {
                Write-Host "[NOT RUN] request budget on webkit - WebKit is not installed here, so the nightly's engine was not checked" -ForegroundColor Yellow
            }
            elseif ($webkitBudget -eq 5) {
                Write-Host "[NOT RUN] request budget on webkit - no request-budget test in this repo" -ForegroundColor Yellow
            }
            elseif ($webkitBudget -ne 0) {
                Fail "request budget on webkit failed (exit $webkitBudget): a budget test failed on WebKit, or the run could not be confirmed."
            }
        }
        # webkit-budget:end
    }

    # Runtime write probe, second half: any file the unit and e2e runs left under a code folder.
    Write-Host "==> runtime write probe..." -ForegroundColor Cyan
    & $python -m fleet_ratchets.runtime_write_ratchet --probe $runtimeSnapshot
    $probeExit = $LASTEXITCODE
    if ($probeExit -eq 3) { Fail "runtime write probe NOT CONFIRMED (the snapshot could not be read)." }
    if ($probeExit -ne 0) { Fail "runtime write probe failed: the test runs left a file under a code folder." }
}
finally {
    Pop-Location
}

$sw.Stop()
Write-Host ""
Write-Host ("[OK] Ready to ship -- all checks passed in {0:n1}s." -f $sw.Elapsed.TotalSeconds) -ForegroundColor Green
Complete-Gate 0
