param([Parameter(Mandatory = $true)][string]$Guid)

# 此脚本仅构造 Catalog POST 表单字段，不发起网络请求。
$ErrorActionPreference = "Stop"
if ($Guid -notmatch '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$') {
    exit 2
}
[Console]::Write('updateIDs=[{"size":0,"uidInfo":"' + $Guid + '","updateID":"' + $Guid + '"}]')
