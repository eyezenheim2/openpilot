# Get Side Camera Pictures: copies the side camera's new pictures from the comma (selfdrive/dashcam/side_rec.py,
# the "side camera pictures" switch) into Documents\Side Camera on this computer, one folder a day. Only pictures
# not already here are copied; nothing is deleted on either side. The comma has to be home on the same Wi-Fi.
# Run it with "Get Side Camera Pictures.cmd" next to it (double-click), or: powershell -File get_side_pictures.ps1
param(
  [string]$Comma = '192.168.12.170',
  [string]$Dest = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Side Camera'),
  [switch]$NoPause
)
$ErrorActionPreference = 'Stop'
$Remote = '/data/media/0/sidecam'
$Key = Join-Path $HOME '.ssh\comma_ed25519'
$SshArgs = "-i `"$Key`" -o BatchMode=yes -o ConnectTimeout=10 comma@$Comma"

function Finish([string]$msg) {
  Write-Host $msg
  if (-not $NoPause) { Read-Host 'Press Enter to close' | Out-Null }
}

New-Item -ItemType Directory -Force $Dest | Out-Null
Write-Host "Looking for new side camera pictures on the comma ($Comma)..."
$listing = cmd /c "ssh $SshArgs `"cd $Remote 2>/dev/null && find . -name '[0-9]*.jpg' | sed 's|^\./||' | sort`""
if ($LASTEXITCODE -ne 0) { Finish "Couldn't reach the comma. Is it home and on the Wi-Fi?"; exit 1 }

$missing = @($listing | Where-Object { $_ -and -not (Test-Path (Join-Path $Dest ($_ -replace '/', '\'))) })
if ($missing.Count -eq 0) {
  Finish "Nothing new. All $(@($listing).Count) pictures are already in $Dest"
  exit 0
}

Write-Host "Copying $($missing.Count) new pictures..."
$listFile = Join-Path $env:TEMP 'side_pictures_list.txt'
[IO.File]::WriteAllText($listFile, (($missing -join "`n") + "`n"))  # LF only: tar on the comma reads it
# cmd's pipe passes the pictures through untouched (PowerShell 5.1's would mangle them)
cmd /c "type `"$listFile`" | ssh $SshArgs `"cd $Remote && tar cf - -T -`" | tar xf - -C `"$Dest`""
$ok = $LASTEXITCODE -eq 0
Remove-Item $listFile -ErrorAction SilentlyContinue
if ($ok) {
  Finish "Done: $($missing.Count) new pictures in $Dest"
  Start-Process explorer.exe $Dest
} else {
  Finish "The copy stopped partway. Run it again to copy the rest."
  exit 1
}
