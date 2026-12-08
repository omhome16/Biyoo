#Requires -Version 7.0
param([switch]$LocalModel, [switch]$SkipCheckpointCheck)

$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1:38700/api/v1'
$sandbox = 'http://127.0.0.1:38781'

function Request-Json($Url, $Method = 'Get', $Body = $null, $Status = 200) {
    $options = @{ Method = $Method; SkipHttpErrorCheck = $true; TimeoutSec = 35 }
    if ($null -ne $Body) {
        $options.ContentType = 'application/json'
        $options.Body = ConvertTo-Json -InputObject $Body -Depth 6 -Compress
    }
    $response = Invoke-WebRequest $Url @options
    if ($response.StatusCode -ne $Status) { throw "$Method $Url returned $($response.StatusCode): $($response.Content)" }
    $response.Content | ConvertFrom-Json
}

function Api($Path, $Method = 'Get', $Body = $null, $Status = 200) {
    Request-Json "$base/$Path" $Method $Body $Status
}

function Wait-Run($Id, $Status = 'COMPLETED', $Seconds = 80) {
    $deadline = [DateTime]::UtcNow.AddSeconds($Seconds)
    do {
        $run = Api "runs/$Id"
        if ($run.status -eq $Status) { return $run }
        if ($run.status -in 'FAILED','INCOMPLETE','COMPLETED') { throw "Unexpected run status $($run.status): $($run.answer) $($run.error)" }
        Start-Sleep -Milliseconds 550
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Run $Id did not reach $Status. Last state: $($run.status)"
}

if (@(Api bots).Count) { throw 'This test requires a fresh disposable workspace.' }
$bot = Api bots Post @{ name = 'Delete this bot' } 201
$team = Api teams Post @{ name = 'Deletion team' } 201
$pendingBot = Api bots Post @{ name = 'Pending approval' } 201
$pending = Api "bots/$($pendingBot.id)/messages" Post @{ content = 'Run a mock external send tool.' } 202
$waiting = Wait-Run $pending.run_id 'WAITING_APPROVAL'
$null = Api "bots/$($bot.id)/routines" Post @{ name = 'Test routine'; prompt = 'hello'; trigger = 'webhook' } 201
$null = Request-Json "$sandbox/files/write" Post @{ path = "/workspace/bots/$($bot.id)/private.txt"; content = 'private fixture' }
$null = Request-Json "$sandbox/files/write" Post @{ path = '/workspace/shared/reset-proof.txt'; content = 'shared fixture' }
$run = Api "bots/$($team.coordinator.id)/messages" Post @{ content = 'Count workspace entries and write a workspace report.' } 202
$null = Wait-Run $run.run_id
$artifact = @(Api "bots/$($team.coordinator.id)/artifacts")[0]
if (-not $artifact) { throw 'Expected a team download in the test fixture.' }

$deleted = Api "bots/$($bot.id)" Delete
if ($deleted.deleted_bot_ids.Count -ne 1 -or $deleted.deleted_bot_ids[0] -ne $bot.id) { throw 'Deleted the wrong bot.' }
$null = Api "bots/$($bot.id)/messages" Get $null 404
$null = Request-Json "$sandbox/files/read" Post @{ path = "/workspace/bots/$($bot.id)/private.txt" } 404
$null = Request-Json "$sandbox/files/read" Post @{ path = '/workspace/shared/reset-proof.txt' }
$null = Api "approvals/$($waiting.approval_id)"
Write-Host 'PASS: Delete bot removed its own folder and left other bots and general shared files available'

$deletedTeam = Api "bots/$($team.writer.id)" Delete
if ($deletedTeam.deleted_bot_ids.Count -ne 3) { throw 'Deleting a fixed team should remove the trio.' }
$null = Api "runs/$($run.run_id)" Get $null 404
$null = Request-Json "$sandbox/files/read" Post @{ path = $artifact.path } 404
Write-Host 'PASS: the fixed team, handoffs, downloads, and run context were removed together'

$null = Api 'workspace/reset' Post @{ confirmation = 'WRONG' } 422
$null = Api 'workspace/reset' Post @{ confirmation = 'RESET' }
if (@(Api bots).Count) { throw 'Reset did not empty the roster.' }
$null = Api "approvals/$($waiting.approval_id)" Get $null 404
$null = Request-Json "$sandbox/files/read" Post @{ path = '/workspace/shared/reset-proof.txt' } 404
if (-not $SkipCheckpointCheck) {
    $counts = docker compose -p biyoo-reset-proof exec -T postgres psql -X -U biyoo -d biyoo -Atc 'SELECT (SELECT count(*) FROM checkpoints) + (SELECT count(*) FROM checkpoint_blobs) + (SELECT count(*) FROM checkpoint_writes) + (SELECT count(*) FROM routine_triggers);'
    if ($LASTEXITCODE -or [int]$counts -ne 0) { throw 'Workspace reset left saved checkpoints or queued routines.' }
    Write-Host 'PASS: the checkpoint database and queued routines were cleared'
}
Write-Host 'PASS: workspace reset removed pending approvals, files, and bot history'

$model = if ($LocalModel) { 'local' } else { 'demo' }
$intro = @{ display_name = 'Ada'; focus = 'Help me make onboarding checklists.'; model_provider = $model }
$main = Api 'workspace/start' Post $intro 201
$again = Api 'workspace/start' Post $intro 201
if (-not $main.is_main -or $main.id -ne $again.id -or $main.system_prompt -notmatch 'Ada' -or @(Api bots).Count -ne 1) {
    throw 'Onboarding must create just one main bot with the introduction.'
}
Write-Host 'PASS: onboarding stored the introduction and created exactly one main bot'

if ($LocalModel) {
    $prompt = 'Create a specialist named Checklist Writer and assign it this task: Write a two-step onboarding checklist for a new desk and save it as desk.md. Let the specialist do the writing, then tell me how it went.'
    $assigned = Api "bots/$($main.id)/messages" Post @{ content = $prompt } 202
    $null = Wait-Run $assigned.run_id 'COMPLETED' 160
    $owned = @(Api bots | Where-Object owner_id -eq $main.id)
    $work = @(Api "teams/$($main.id)/work")
    if ($owned.Count -ne 1 -or $work.Count -ne 1 -or $work[0].specialist_id -ne $owned[0].id -or
        $work[0].state -ne 'COMPLETED' -or $work[0].filename -ne 'desk.md') {
        throw "Main bot did not finish through a named specialist. $($work | ConvertTo-Json -Compress -Depth 4)"
    }
    if ((Invoke-WebRequest "$base/bots/$($main.id)/artifacts/$($work[0].artifact_id)").StatusCode -ne 200) {
        throw 'The specialist result was not downloadable from the main bot.'
    }
    Write-Host 'PASS: local Qwen created one named specialist, passed its assignment, and returned the download'
    $removed = Api "bots/$($main.id)" Delete
    if ($removed.deleted_bot_ids.Count -ne 2 -or @(Api bots).Count) { throw 'Deleting the main bot left an owned specialist.' }
    Write-Host 'PASS: deleting the main bot also removed its specialist'
}
