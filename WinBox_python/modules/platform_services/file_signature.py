"""读取 Windows 文件数字签名，不执行下载文件。"""
import base64
import json
import os
from pathlib import Path
import subprocess
import time

SUPPORTED_SUFFIXES = frozenset({".exe", ".dll", ".msi", ".msu", ".msp", ".sys", ".cat", ".cab", ".ps1"})

def classify_signature(data):
    """分类系统验签结果；只判断签名有效性，不核对指定厂商。"""
    status = str(data.get("status", ""))
    mapping = {"Valid": "valid", "NotSigned": "unsigned", "HashMismatch": "invalid",
               "NotTrusted": "unavailable", "NotSupportedFileFormat": "unsupported"}
    return {"status": mapping.get(status, "unavailable"),
            "publisher": str(data.get("publisher", "") or ""),
            "detail": str(data.get("detail", "") or status)[:500]}

def inspect_signature(path, cancel=None, timeout=30):
    """后台验签；超时或取消后回收本次子进程，返回状态和详情。"""
    if cancel is not None and cancel.is_set():
        return {"status": "cancelled"}
    path = Path(path)
    if path.suffix.lower() not in SUPPORTED_SUFFIXES:
        return {"status": "unsupported"}
    try:
        path = path.resolve(strict=True)
        before = path.stat()
        literal = str(path).replace("'", "''")
        script = (
            "$ErrorActionPreference='Stop'; "
            "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); "
            f"$s=Get-AuthenticodeSignature -LiteralPath '{literal}'; "
            "$p=''; if($s.SignerCertificate){"
            "$p=$s.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName,$false)}; "
            "@{status=[string]$s.Status;publisher=$p;detail=[string]$s.StatusMessage} | ConvertTo-Json -Compress"
        )
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        # Windows PowerShell must use its own modules, not modules inherited from a different runtime.
        env = {key: value for key, value in os.environ.items() if key.casefold() != "psmodulepath"}
        env["PSModulePath"] = str(executable.parent / "Modules")
        process = subprocess.Popen(
            [str(executable), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=env,
        )
        try:
            deadline = time.monotonic() + timeout
            while True:
                if cancel is not None and cancel.is_set():
                    return {"status": "cancelled"}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"status": "unavailable", "detail": "检查超时，请检查网络和系统证书"}
                try:
                    output, error = process.communicate(timeout=min(0.25, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
            if process.returncode:
                return {"status": "unavailable", "detail": error.decode("utf-8", errors="replace").strip()[:500]}
            after = path.stat()
            identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
            if identity(before) != identity(after):
                return {"status": "unavailable", "detail": "检查期间文件发生变化，请重新下载或检查"}
            data = json.loads(output.decode("utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("Invalid signature response")
            return classify_signature(data)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        return {"status": "unavailable", "detail": str(exc)[:500]}
