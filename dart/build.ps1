# Run on Windows with the Dart SDK on PATH.
$ErrorActionPreference='Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    function Invoke-FinderDartStep {
        & dart @args
        if ($LASTEXITCODE -ne 0) { throw "Dart step failed: $args" }
    }
    Invoke-FinderDartStep pub get --enforce-lockfile
    Invoke-FinderDartStep analyze
    Invoke-FinderDartStep run test/match_test.dart
    Invoke-FinderDartStep run test/quiet_sync.dart
    Invoke-FinderDartStep compile js web/jobs.dart -O2 --no-source-maps -o ../web/jobs.dart.js
    Invoke-FinderDartStep compile exe bin/jobfinder.dart -o ../JobFinder.exe
} finally { Pop-Location }
