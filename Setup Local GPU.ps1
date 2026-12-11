$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Assert-Command([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed." }
}

$venvPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    python -m venv .venv
    Assert-Command 'Python environment creation'
}
& $venvPython -m pip install -r requirements.txt
Assert-Command 'FieldTrack dependency installation'
& $venvPython -m pip install --no-cache-dir torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cu126
Assert-Command 'CUDA PyTorch installation'
& $venvPython -m pip install -r requirements-local.txt
Assert-Command 'Local GPU dependency installation'
& $venvPython -c 'import torch; assert torch.cuda.is_available(), "CUDA unavailable"; print(torch.cuda.get_device_name(0))'
Assert-Command 'CUDA check'

$modelDir = Join-Path $PSScriptRoot '.local-models'
New-Item -ItemType Directory -Path $modelDir -Force | Out-Null
$repo = Join-Path $modelDir 'samurai'
if (-not (Test-Path -LiteralPath "$repo/.git")) {
    git clone https://github.com/yangchris11/samurai.git $repo
    Assert-Command 'SAMURAI download'
}
git -C $repo checkout --quiet --detach 76ba195984892b0d1e3db5d9c9f90bb62175680a
Assert-Command 'SAMURAI revision checkout'
$checkpoint = Join-Path $modelDir 'sam2.1_hiera_tiny.pt'
if (-not (Test-Path -LiteralPath $checkpoint)) {
    curl.exe --fail --location --retry 2 --output "$checkpoint.part" 'https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_tiny.pt'
    Assert-Command 'SAM 2.1 checkpoint download'
    Move-Item -LiteralPath "$checkpoint.part" -Destination $checkpoint
}
Write-Host 'Local GPU setup is ready. Use Start FieldTrack.cmd to launch the app.'
