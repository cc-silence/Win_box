param(
    [Parameter(Mandatory = $true)][string]$CurlPath,
    [Parameter(Mandatory = $true)][string]$Url,
    [Parameter(Mandatory = $true)][string]$OutputPath,
    [string]$ProxyUrl = ""
)

# 作用：使用内置 curl 续传下载，并在控制台显示简洁的进度百分比和实时速度。
# 输入：CurlPath 是随工具箱携带的 curl.exe；Url 是经过 Catalog 校验的官方地址；
# OutputPath 是下载文件位置；ProxyUrl 是可选 HTTP 代理。
# 返回：curl 成功时返回 0，失败时输出底层错误并返回 curl 的退出码。
# 副作用：会创建或继续写入 OutputPath，已存在文件会通过 --continue-at - 断点续传。

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# curl 由 PowerShell 创建后，单纯关闭 BAT 可能使 curl 脱离父进程继续运行。
# Windows Job Object 的 KILL_ON_JOB_CLOSE 标志可让 Job 句柄关闭时自动结束其中所有进程。
if (-not ([System.Management.Automation.PSTypeName]"WinToolboxCurlJob").Type) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class WinToolboxCurlJob
{
    private const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000;
    private const int JobObjectExtendedLimitInformation = 9;

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public IntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct IO_COUNTERS
    {
        public ulong ReadOperationCount;
        public ulong WriteOperationCount;
        public ulong OtherOperationCount;
        public ulong ReadTransferCount;
        public ulong WriteTransferCount;
        public ulong OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateJobObject(IntPtr jobAttributes, string name);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint infoLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr handle);

    public static IntPtr CreateKillOnCloseJob()
    {
        IntPtr job = CreateJobObject(IntPtr.Zero, null);
        if (job == IntPtr.Zero)
            throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());

        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        int size = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
        IntPtr buffer = Marshal.AllocHGlobal(size);
        try
        {
            Marshal.StructureToPtr(limits, buffer, false);
            if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, buffer, (uint)size))
            {
                CloseHandle(job);
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            }
            return job;
        }
        finally
        {
            Marshal.FreeHGlobal(buffer);
        }
    }
}
'@
}

function Quote-Argument {
    param([string]$Value)

    # ProcessStartInfo.Arguments 需要自行引用空格路径；下载 URL 和代理地址也统一处理，
    # 避免工具箱被放入带空格目录时无法启动 curl。
    return '"' + $Value.Replace('"', '\"') + '"'
}

function Invoke-Curl {
    param([string[]]$Arguments)

    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = $CurlPath
    $startInfo.Arguments = (($Arguments | ForEach-Object { Quote-Argument $_ }) -join ' ')
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $startInfo
    if (-not $process.Start()) {
        throw "无法启动内置 curl。"
    }
    return $process
}

if (-not (Test-Path -LiteralPath $CurlPath -PathType Leaf)) {
    Write-Error "缺少内置 curl：$CurlPath"
    exit 2
}

# 调用方可能传入 bin\.. 这类可用但不直观的相对路径；统一转为真实绝对路径，
# 让用户看到的保存位置与资源管理器中的目录完全一致。
$OutputPath = [System.IO.Path]::GetFullPath($OutputPath)
$directory = Split-Path -Parent $OutputPath
if (-not (Test-Path -LiteralPath $directory -PathType Container)) {
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
}
[Console]::WriteLine("保存位置：" + $OutputPath)

$downloadJob = [IntPtr]::Zero
try {
    $proxyArguments = @()
    if (-not [string]::IsNullOrWhiteSpace($ProxyUrl)) {
        $proxyArguments = @("--proxy", $ProxyUrl)
    }
    else {
        # 直连页关闭代理时，显式覆盖系统及环境变量代理，不能只依赖空参数。
        $proxyArguments = @("--noproxy", "*")
    }

    # 先读取远端大小，进度百分比以服务器确认的完整文件长度计算，不用猜测值。
    # 旧工具箱 wget 一直使用 --no-check-certificate。内置 curl 使用 LibreSSL，
    # 在部分代理证书链不完整的电脑上会报 curl 60；下载后仍由 BAT 验证 Microsoft 签名。
    $headArguments = @("-L", "--insecure", "--fail", "--silent", "--show-error", "--head", "--dump-header", "-", "--output", "NUL") + $proxyArguments + @($Url)
    $headProcess = Invoke-Curl -Arguments $headArguments
    $headOutput = $headProcess.StandardOutput.ReadToEnd()
    $headError = $headProcess.StandardError.ReadToEnd()
    $headProcess.WaitForExit()
    $totalBytes = 0L
    if ($headProcess.ExitCode -eq 0) {
        # HEAD 请求没有正文，curl 的 content_length_download 会是 0；直接读取最终响应头的
        # Content-Length 才能得到完整文件大小并计算百分比。
        $lengthMatches = [regex]::Matches($headOutput, '(?im)^Content-Length:\s*(\d+)\s*$')
        if ($lengthMatches.Count -gt 0) {
            [void][long]::TryParse($lengthMatches[$lengthMatches.Count - 1].Groups[1].Value, [ref]$totalBytes)
        }
    }

    $downloadArguments = @(
        "-L", "--insecure", "--fail", "--retry", "5", "--retry-delay", "3", "--connect-timeout", "30",
        "--continue-at", "-", "--silent", "--show-error", "--user-agent", "Mozilla/5.0",
        "--output", $OutputPath
    ) + $proxyArguments + @($Url)
    $downloadProcess = Invoke-Curl -Arguments $downloadArguments
    $downloadJob = [WinToolboxCurlJob]::CreateKillOnCloseJob()
    if (-not [WinToolboxCurlJob]::AssignProcessToJobObject($downloadJob, $downloadProcess.Handle)) {
        $downloadProcess.Kill()
        throw "无法将 curl 绑定到下载脚本生命周期。"
    }
    $errorTask = $downloadProcess.StandardError.ReadToEndAsync()

    $lastBytes = if (Test-Path -LiteralPath $OutputPath) { (Get-Item -LiteralPath $OutputPath).Length } else { 0L }
    $lastTime = [datetime]::UtcNow
    while (-not $downloadProcess.HasExited) {
        Start-Sleep -Milliseconds 500
        $now = [datetime]::UtcNow
        $currentBytes = if (Test-Path -LiteralPath $OutputPath) { (Get-Item -LiteralPath $OutputPath).Length } else { 0L }
        $elapsed = ($now - $lastTime).TotalSeconds
        $speed = if ($elapsed -gt 0) { [math]::Max(0, ($currentBytes - $lastBytes) / $elapsed) } else { 0 }
        if ($totalBytes -gt 0) {
            $percent = [math]::Min(100, 100 * $currentBytes / $totalBytes)
            $line = "进度: {0,6:N2}% | 速度: {1,7:N2} MB/s" -f $percent, ($speed / 1MB)
            [Console]::Write("`r" + $line)
        }
        else {
            $line = "已下载: {0,8:N2} MB | 速度: {1,7:N2} MB/s" -f ($currentBytes / 1MB), ($speed / 1MB)
            [Console]::Write("`r" + $line)
        }
        $lastBytes = $currentBytes
        $lastTime = $now
    }
    $downloadProcess.WaitForExit()
    $downloadError = $errorTask.GetAwaiter().GetResult()
    [Console]::WriteLine()
    if ($downloadProcess.ExitCode -ne 0) {
        if ($downloadError) { [Console]::Error.WriteLine($downloadError.Trim()) }
        exit $downloadProcess.ExitCode
    }
    exit 0
}
catch {
    [Console]::Error.WriteLine("下载准备失败：" + $_.Exception.Message)
    exit 1
}
finally {
    # 无论正常完成、出错、用户关闭 BAT 或 PowerShell 被终止，关闭 Job 都会终止残留 curl。
    if ($downloadJob -ne [IntPtr]::Zero) {
        [void][WinToolboxCurlJob]::CloseHandle($downloadJob)
    }
}
