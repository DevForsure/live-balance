# Run in an ELEVATED PowerShell on the Windows host.
# Removes the temporary port-forward rule; WSL mirrored mode + firewall=true handles 8086.
netsh interface portproxy delete v4tov4 listenport=8086 listenaddress=0.0.0.0 2>$null
netsh interface portproxy show all
