<#
.SYNOPSIS
  Publish the committed folder site/ to GitHub Pages: https://rokbenko.github.io/caap/ and /slides.html

.DESCRIPTION
  Splits the history of site/ off the current branch and pushes it to the branch gh-pages. Only what is
  committed is published, so a half-edited page never goes out. GitHub needs about a minute to show it.
#>
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if (git status --porcelain -- site) { throw 'site/ has uncommitted changes: commit them first, only commits are published.' }
$commit = (git subtree split --prefix site HEAD | Select-Object -Last 1)
if (-not $commit) { throw 'git subtree split gave no commit' }
git push origin "${commit}:refs/heads/gh-pages" --force
if ($LASTEXITCODE -ne 0) { throw 'the push to gh-pages failed' }
Write-Host 'Published. Open https://rokbenko.github.io/caap/ in a private window in about a minute.'
