#Requires -Version 7.0
param([int]$ControlPort = 38600, [int]$SandboxPort = 38681, [string]$Project = 'biyoo-reliability-proof')

$ErrorActionPreference = 'Stop'
if ($Project -notmatch '^biyoo-reliability-[a-z0-9-]+$') { throw 'Use a disposable reliability test project.' }
$base = "http://127.0.0.1:$ControlPort/api/v1"
$formUrl = 'http://127.0.0.1:8790/browser-form.html'

function Call([string]$Path, [string]$Method = 'Get', $Body = $null, [int]$Status = 200) {
    $options = @{ Method = $Method; SkipHttpErrorCheck = $true; TimeoutSec = 15 }
    if ($null -ne $Body) {
        $options.ContentType = 'application/json'
        $options.Body = ConvertTo-Json -InputObject $Body -Compress -Depth 9
    }
    $response = Invoke-WebRequest "$base/$Path" @options
    if ($response.StatusCode -ne $Status) { throw "$Method $Path returned $($response.StatusCode): $($response.Content)" }
    if ($response.Headers.'Content-Disposition') {
        return $(if ($response.Content -is [byte[]]) { [Text.Encoding]::UTF8.GetString($response.Content) } else { $response.Content })
    }
    return $response.Content | ConvertFrom-Json
}

function Compose {
    docker compose -p $Project @args
    if ($LASTEXITCODE) { throw "Docker Compose failed: $args" }
}

function Run-To-End([string]$RunId, [switch]$ApproveRepeat, [string[]]$AllowedApprovals = @()) {
    $deadline = [DateTime]::UtcNow.AddSeconds(230)
    $decisions = [System.Collections.Generic.List[string]]::new()
    do {
        $run = Call "runs/$RunId"
        if ($run.status -eq 'FAILED') { throw "Run failed: $($run.error)" }
        if ($run.status -eq 'INCOMPLETE') { throw "Run incomplete: $($run.answer)" }
        if ($run.status -eq 'COMPLETED') { return @{ Run = $run; Approvals = $decisions.ToArray() } }
        if ($run.status -eq 'WAITING_APPROVAL') {
            $approval = Call "approvals/$($run.approval_id)"
            if ($approval.status -eq 'PENDING') {
                if ($approval.tool_name -notin $AllowedApprovals) { throw "Unexpected approval: $($approval.tool_name)" }
                $decisions.Add($approval.tool_name)
                $null = Call "approvals/$($approval.id)/resolve" Post @{
                    decision = 'APPROVED'; repeat_for_run = $ApproveRepeat -and $approval.tool_name -eq 'browser_submit'
                } 202
            }
        }
        Start-Sleep -Milliseconds 600
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Timed out waiting for $RunId."
}

$fixture = Join-Path $PSScriptRoot 'fixtures/browser-form.html'
Compose exec -T sandbox-dev mkdir -p /tmp/biyoo-reliability-form
Compose cp $fixture 'sandbox-dev:/tmp/biyoo-reliability-form/browser-form.html'
Compose exec -d sandbox-dev /opt/biyoo-venv/bin/python -m http.server 8790 --bind 127.0.0.1 --directory /tmp/biyoo-reliability-form

$tester = Call 'bots' Post @{ name = 'Local browser reliability proof'; model_provider = 'local' } 201
$run = Call "bots/$($tester.id)/messages" Post @{
    skill = 'browser-form'
    content = "Open $formUrl in the browser and inspect it. Use browser_submit on Full name and Submit sample. Submit values A1, A2, A3, A4, A5, A6, A7, A8, A9, A10 in order, one call per value. Keep submitting on this same page until Total submissions shows 10. The tool returns the page after every submission. Tell me the observed total."
} 202
$done = Run-To-End $run.run_id -ApproveRepeat -AllowedApprovals browser_goto,browser_submit
$tools = (Call "runs/$($run.run_id)/tools").tools
$submits = @($tools | Where-Object { $_.tool_name -eq 'browser_submit' -and $_.status -eq 'COMPLETED' })
if ($submits.Count -ne 10 -or $done.Approvals.Count -ne 2) {
    throw "Expected ten submissions and two approvals. Found $($submits.Count) submissions and $($done.Approvals.Count) approvals. $($done.Run.answer)"
}
$values = $submits | ForEach-Object { $_.result.submitted }
if (($values -join ',') -ne 'A1,A2,A3,A4,A5,A6,A7,A8,A9,A10') { throw 'The observed values did not match the requested sequence.' }
if ($submits[-1].result.text -notmatch 'Total submissions: 10') { throw 'The page did not confirm ten submissions.' }
Write-Host 'PASS: local Qwen completed ten submissions with one navigation approval and one form approval'

$fresh = Call "bots/$($tester.id)/messages" Post @{
    skill = 'browser-form'
    content = 'Inspect the currently open page without navigating. Use browser_submit once on Full name and Submit sample with value A11.'
} 202
$deadline = [DateTime]::UtcNow.AddSeconds(75)
do {
    $waiting = Call "runs/$($fresh.run_id)"
    if ($waiting.status -in 'COMPLETED','FAILED','INCOMPLETE') { throw 'The next run did not ask for its own approval.' }
    if ($waiting.status -eq 'WAITING_APPROVAL') { break }
    Start-Sleep -Milliseconds 650
} while ([DateTime]::UtcNow -lt $deadline)
if ($waiting.status -ne 'WAITING_APPROVAL') { throw 'The next run did not reach an approval.' }
$approval = Call "approvals/$($waiting.approval_id)"
if ($approval.tool_name -ne 'browser_submit') { throw 'Expected a new approval for the same submit controls.' }
$null = Call "approvals/$($approval.id)/resolve" Post @{ decision = 'REJECTED' } 202
$null = Run-To-End $fresh.run_id
$rejectedTools = (Call "runs/$($fresh.run_id)/tools").tools
if (@($rejectedTools | Where-Object tool_name -eq browser_submit).Count) { throw 'The rejected action was executed.' }
Write-Host 'PASS: repeat approval expired with the original run and rejection prevented submission'

$team = Call 'teams' Post @{ name = 'HTML reliability proof'; model_provider = 'demo' } 201
$coordinator = $team.coordinator.id
$demo = Call "bots/$coordinator/messages" Post @{ content = 'Write a blueprint for an HTML game, then create it.' } 202
$result = Run-To-End $demo.run_id
if (@(Call "runs/$($demo.run_id)/handoffs").Count -or $result.Run.answer -notmatch 'Local model') {
    throw 'The demo created unrelated work for an unsupported request.'
}
$members = @(Call "teams/$coordinator/model" Patch @{ model_provider = 'local' })
if ($members.Count -ne 3 -or @($members | Where-Object model_provider -NE local).Count) {
    throw 'The team model setting did not update all three roles.'
}
Write-Host 'PASS: demo explained its limits and the full team switched to Qwen'

$report = Call "bots/$coordinator/messages" Post @{
    content = 'Have the researcher count workspace entries and save research notes. Then ask the writer to read the research handoff and create one self-contained HTML file named workspace.html with title Workspace status and the counts. Return the saved file.'
} 202
$done = Run-To-End $report.run_id
$outputs = @(Call "bots/$coordinator/artifacts")
$html = $outputs | Where-Object filename -Like '*.html' | Select-Object -First 1
if (-not $html) { throw "The requested HTML output did not appear. $($done.Run.answer)" }
$document = Call "bots/$coordinator/artifacts/$($html.id)"
if ($document -notmatch '(?is)<html\b.*</html>' -or $document -notmatch '(?i)workspace') { throw 'The downloaded artifact is not the requested HTML report.' }
Write-Host 'PASS: Qwen delivered a real HTML file and the coordinator can find it in Outputs'
