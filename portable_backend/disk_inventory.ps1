# Read-only physical disk / volume associations. No scheduling or disk writes.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$result = @(foreach ($disk in Get-CimInstance Win32_DiskDrive) {
    $volumes = @(foreach ($partition in Get-CimAssociatedInstance -InputObject $disk -Association Win32_DiskDriveToDiskPartition) {
        foreach ($volume in Get-CimAssociatedInstance -InputObject $partition -Association Win32_LogicalDiskToPartition) {
            [string]$volume.DeviceID
        }
    })
    [ordered]@{
        key = "PhysicalDrive$($disk.Index)"
        index = [int]$disk.Index
        model = [string]$disk.Model
        size_bytes = [long]$disk.Size
        volumes = @($volumes | Sort-Object -Unique)
    }
})
ConvertTo-Json -InputObject $result -Depth 4 -Compress
