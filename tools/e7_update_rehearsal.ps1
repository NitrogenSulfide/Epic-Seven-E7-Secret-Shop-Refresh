<#
Rehearse a one-click update end to end before a real release (maintainer tool; PowerShell 7, Windows).

  Build    Patched build of this commit (test repository + throwaway signing key, never the
           release key), an "old" copy at the current VERSION under -Root with a Desktop
           shortcut, and a signed "new" zip at -NewVersion.
  Publish  Create the public test repository if needed, publish the new zip as its latest
           release, and set aside the update-check cache so the old copy checks at once.
  Cleanup  Delete that release and tag (-DeleteRepo: the repository too; needs the gh
           delete_repo scope), stop the rehearsal's own adb server, recycle the rehearsal
           folders and shortcut, restore the update-check cache, remove the build worktree.

Nothing here touches the real repository, its releases or the release key. The patch lives
only in a detached worktree under -Work and is never pushed.

  pwsh tools/e7_update_rehearsal.ps1 -Stage Build -BuildPython <venv python> -InputHelper <e7_wine_input.exe>
  pwsh tools/e7_update_rehearsal.ps1 -Stage Publish
  (run the old copy from the Desktop shortcut, Update now, check, roll back...)
  pwsh tools/e7_update_rehearsal.ps1 -Stage Cleanup [-DeleteRepo]
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Build', 'Publish', 'Cleanup')][string] $Stage,
    [string] $BuildPython,
    [string] $InputHelper,
    [string] $TestRepo = 'NitrogenSulfide/e7-update-test',
    [string] $NewVersion,
    [string] $Work,
    [string] $Root = (Join-Path ([Environment]::GetFolderPath('Desktop')) 'E7 update rehearsal'),
    [switch] $DeleteRepo
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
if (-not $Work) { $Work = Join-Path $repository '.local-state\update-rehearsal' }
$Work = [IO.Path]::GetFullPath($Work)
$Root = [IO.Path]::GetFullPath($Root)
$record = Join-Path $Work 'rehearsal.json'
$shortcut = Join-Path ([Environment]::GetFolderPath('Desktop')) 'E7 update rehearsal.lnk'
$dataDir = if ($env:E7_DATA_DIR) { [IO.Path]::GetFullPath([Environment]::ExpandEnvironmentVariables($env:E7_DATA_DIR)) }
           else { Join-Path $env:LOCALAPPDATA 'E7 Secret Shop Refresh' }
if ($TestRepo -ieq 'NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh') { throw 'Use a separate test repository.' }
Add-Type -AssemblyName Microsoft.VisualBasic

function Send-ToRecycleBin([string] $Path) {
    if (Test-Path -LiteralPath $Path -PathType Container) {
        [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($Path, 'OnlyErrorDialogs', 'SendToRecycleBin')
    } elseif (Test-Path -LiteralPath $Path) {
        [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($Path, 'OnlyErrorDialogs', 'SendToRecycleBin')
    }
}

function Invoke-Checked([string] $What, [scriptblock] $Command) {
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit $LASTEXITCODE)." }
}

function Read-Record {
    if (-not (Test-Path -LiteralPath $record)) { throw "No rehearsal at $Work; run -Stage Build first." }
    Get-Content -Raw -LiteralPath $record | ConvertFrom-Json
}

function Step-Version([string] $Version) {
    $parts = $Version.Split('.')
    $parts[-1] = [string]([int]$parts[-1] + 1)
    $parts -join '.'
}

switch ($Stage) {
    'Build' {
        if (-not $BuildPython -or -not $InputHelper) { throw '-Stage Build needs -BuildPython and -InputHelper.' }
        if (Test-Path -LiteralPath $Work) { throw "$Work exists; run -Stage Cleanup first." }
        if (Test-Path -LiteralPath $Root) { throw "$Root exists; run -Stage Cleanup first." }
        $python = (Resolve-Path -LiteralPath $BuildPython).Path
        $status = @(& git -C $repository status --porcelain=v1 --untracked-files=all)
        if ($status.Count -ne 0) { throw 'Commit first: the rehearsal builds HEAD.' }
        $commit = (& git -C $repository rev-parse HEAD).Trim()
        $oldVersion = (Get-Content -Raw -LiteralPath (Join-Path $repository 'VERSION')).Trim()
        if (-not $NewVersion) { $NewVersion = Step-Version $oldVersion }
        New-Item -ItemType Directory -Path $Work | Out-Null
        $source = Join-Path $Work 'src'
        Invoke-Checked 'git worktree add' { git -C $repository worktree add --detach $source $commit }
        $key = Join-Path $Work 'test-key.json'
        Invoke-Checked 'patch' { & $python (Join-Path $PSScriptRoot 'e7_update_rehearsal_helper.py') patch $source --repo $TestRepo --key $key }
        Invoke-Checked 'rehearsal commit' {
            git -C $source commit -q -a -m "Update rehearsal build: $TestRepo and a throwaway key (never push)"
        }
        $build = Join-Path $Work 'build'
        Invoke-Checked 'build' {
            pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $source 'build_release_assets.ps1') `
                -BuildPython $python -OutputDirectory $build -InputHelper $InputHelper
        }
        $oldZip = Join-Path $build "E7ShopRefresh-$oldVersion.zip"
        $release = Join-Path $Work 'release'
        Invoke-Checked 'package' {
            & $python (Join-Path $PSScriptRoot 'e7_update_rehearsal_helper.py') package $oldZip --version $NewVersion --key $key --out $release
        }
        $old = Join-Path $Root 'E7 Secret Shop Refresh'
        New-Item -ItemType Directory -Path $old -Force | Out-Null
        Expand-Archive -LiteralPath $oldZip -DestinationPath $old
        $shell = New-Object -ComObject WScript.Shell
        $link = $shell.CreateShortcut($shortcut)
        $link.TargetPath = Join-Path $old 'E7 Secret Shop Refresh.exe'
        $link.WorkingDirectory = $old
        $link.Description = 'Old copy for the update rehearsal'
        $link.Save()
        [ordered]@{
            commit = $commit; test_repo = $TestRepo; old_version = $oldVersion; new_version = $NewVersion
            old_folder = $old; root = $Root; data_dir = $dataDir; shortcut = $shortcut
            assets = @(Get-ChildItem -LiteralPath $release -File | ForEach-Object { $_.FullName })
            built = (Get-Date).ToString('o')
        } | ConvertTo-Json | Set-Content -LiteralPath $record -Encoding utf8
        "Old copy ${oldVersion}: $old (Desktop shortcut 'E7 update rehearsal')"
        "New release $NewVersion ready in $release. Next: -Stage Publish"
    }
    'Publish' {
        $info = Read-Record
        & gh repo view $info.test_repo --json name 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Invoke-Checked 'gh repo create' {
                gh repo create $info.test_repo --public --add-readme `
                    --description 'Throwaway releases for rehearsing the E7 Secret Shop Refresh updater. Not for use.'
            }
        }
        $tag = "v$($info.new_version)"
        Invoke-Checked 'gh release create' {
            gh release create $tag @($info.assets) --repo $info.test_repo --latest `
                --title "$tag (update rehearsal)" --notes 'Throwaway release for testing the updater. Not for use; deleted after the test.'
        }
        $cache = Join-Path $info.data_dir 'update-check.json'
        $saved = Join-Path $Work 'update-check.json.saved'
        if ((Test-Path -LiteralPath $cache) -and -not (Test-Path -LiteralPath $saved)) {
            Move-Item -LiteralPath $cache -Destination $saved
            "Update-check cache set aside: $saved"
        }
        "Published $tag on https://github.com/$($info.test_repo)/releases"
        "Next: open the Desktop shortcut 'E7 update rehearsal' (UAC prompt), click the update button, Update now."
    }
    'Cleanup' {
        $info = Read-Record
        $tag = "v$($info.new_version)"
        & gh release view $tag --repo $info.test_repo --json tagName 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Invoke-Checked 'gh release delete' { gh release delete $tag --repo $info.test_repo --yes --cleanup-tag }
            "Deleted release $tag"
        }
        if ($DeleteRepo) {
            & gh repo delete $info.test_repo --yes
            if ($LASTEXITCODE -ne 0) { Write-Warning "Could not delete $($info.test_repo); run: gh auth refresh -h github.com -s delete_repo" }
        }
        # Only adb servers started from the rehearsal folders; other adb processes are left alone.
        $rootPrefix = $info.root.TrimEnd('\') + '\'
        Get-Process adb -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($rootPrefix, 'OrdinalIgnoreCase') } |
            ForEach-Object { & $_.Path kill-server 2>$null; "Stopped rehearsal adb server $($_.Id)" }
        $handover = Join-Path $info.data_dir 'update-handover.json'
        if (Test-Path -LiteralPath $handover) {
            $h = Get-Content -Raw -LiteralPath $handover | ConvertFrom-Json
            if ($h.to_folder -and ([string]$h.to_folder).StartsWith($rootPrefix, 'OrdinalIgnoreCase')) { Remove-Item -LiteralPath $handover }
        }
        $cache = Join-Path $info.data_dir 'update-check.json'
        $saved = Join-Path $Work 'update-check.json.saved'
        if (Test-Path -LiteralPath $saved) {
            Move-Item -LiteralPath $saved -Destination $cache -Force
            'Update-check cache restored'
        } elseif (Test-Path -LiteralPath $cache) {
            Remove-Item -LiteralPath $cache  # written by the rehearsal copies; the next real start rechecks
        }
        Send-ToRecycleBin $info.shortcut
        Send-ToRecycleBin $info.root
        $source = Join-Path $Work 'src'
        if (Test-Path -LiteralPath $source) { Invoke-Checked 'git worktree remove' { git -C $repository worktree remove --force $source } }
        Send-ToRecycleBin $Work
        'Rehearsal cleaned up (folders in the Recycle Bin).'
    }
}
