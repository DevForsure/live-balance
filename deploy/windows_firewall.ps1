# Run this in an ELEVATED PowerShell on the Windows host.
# Allows other PCs on the LAN to reach the Live Balance page served inside WSL.
$name = "Live Balance (WSL) 8086"
Remove-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName $name -Direction Inbound -Protocol TCP -LocalPort 8086 -Action Allow | Out-Null
Get-NetFirewallRule -DisplayName $name | Select-Object DisplayName, Enabled, Direction, Action
