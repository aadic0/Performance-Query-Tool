$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$out = "guest_info_$stamp.txt"
"UTC: $((Get-Date).ToUniversalTime().ToString('o'))" | Out-File $out
Get-ComputerInfo | Select-Object WindowsProductName,OsVersion,OsBuildNumber,CsProcessors,CsTotalPhysicalMemory | Out-File $out -Append
Get-CimInstance Win32_Processor | Select-Object Name,NumberOfLogicalProcessors | Out-File $out -Append
Get-CimInstance Win32_LogicalDisk | Select-Object DeviceID,Size,FreeSpace | Out-File $out -Append
Get-Service | Where-Object {$_.Name -match 'mysql|postgres'} | Out-File $out -Append
Write-Host "Saved $out"
