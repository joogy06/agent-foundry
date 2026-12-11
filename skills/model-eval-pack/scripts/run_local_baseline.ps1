# Windows twin of run_local_baseline.sh: same arguments, same BENCH_* variables, same results files.
#
#   .\run_local_baseline.ps1 <profile> ["notes"] [extra local_bench.py args...]
#   e.g. .\run_local_baseline.ps1 2gpu-q4kxl-256k "2x RTX 5060 Ti, UD-Q4_K_XL" --max-tokens 131072
#
# BENCH_OUT     results directory (default ~\local-bench\results); keep it the same across runs
# BENCH_URL     server base URL (default http://127.0.0.1:8080/v1)
# BENCH_SUITES  default coding,longctx,parallel,lcb
# BENCH_PYTHON  Python launcher (default: py -3 if present, else python)
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$RunProfile,
    [Parameter(Position = 1)][string]$Notes = "",
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Extra = @()
)
# Continue, not Stop: Windows PowerShell 5.1 turns a native command's stderr under 2>&1 into error records,
# and Stop would end the run at the first warning Python prints.
$ErrorActionPreference = "Continue"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$out = if ($env:BENCH_OUT) { $env:BENCH_OUT } else { Join-Path $HOME "local-bench\results" }
$url = if ($env:BENCH_URL) { $env:BENCH_URL } else { "http://127.0.0.1:8080/v1" }
$suites = if ($env:BENCH_SUITES) { $env:BENCH_SUITES } else { "coding,longctx,parallel,lcb" }
if ($env:BENCH_PYTHON) { $py = $env:BENCH_PYTHON -split " " }
elseif (Get-Command py -ErrorAction SilentlyContinue) { $py = @("py", "-3") }
else { $py = @("python") }

$healthUrl = ($url -replace "/v1$", "") + "/health"
try { $health = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 $healthUrl).Content } catch { $health = "" }
if ($health -notmatch '"loaded":\s*true') {
    Write-Error "server at $url is not ready (health: $(if ($health) { $health } else { 'no answer' })); start it first"
    exit 2
}
New-Item -ItemType Directory -Force -Path $out | Out-Null
$log = Join-Path $out ("run-{0}-{1}.log" -f (Get-Date -Format "yyyyMMddTHHmmss"), $RunProfile)
Write-Output "profile=$RunProfile out=$out log=$log"
$env:PYTHONUTF8 = "1"
$exe = $py[0]; $pre = @($py | Select-Object -Skip 1)
& $exe @pre (Join-Path $here "local_bench.py") --profile $RunProfile --notes $Notes --base-url $url --out $out `
    --suites $suites @Extra 2>&1 | Tee-Object -FilePath $log
Write-Output ""
& $exe @pre (Join-Path $here "local_bench.py") --compare --out $out
