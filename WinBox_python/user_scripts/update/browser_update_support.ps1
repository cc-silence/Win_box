param([ValidateSet('Check','Stage','ExpandPreset','Extensions','ReadProxy','ApplyProxy','Cleanup')][string]$Action)
$ErrorActionPreference='Stop'
$utf8=New-Object Text.UTF8Encoding($false)
$work=$env:WINBOX_WORK_DIR
$kind=$env:WINBOX_BROWSER_KIND
if($Action -ne 'Check'){
    if(-not $work){throw 'WinBox update workspace is required.'}
    $work=[IO.Path]::GetFullPath($work)
    $app=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
    if($work.TrimEnd('\') -eq [IO.Path]::GetPathRoot($work).TrimEnd('\') -or $work.StartsWith($PSScriptRoot,[StringComparison]::OrdinalIgnoreCase)){
        throw 'The update workspace must not be a drive root or the read-only script directory.'
    }
}
# 同步执行解压工具，最多等待两分钟，超时终止本次子进程并报错。
function Run7z([string[]]$Arguments) {
    $start=New-Object Diagnostics.ProcessStartInfo
    $start.FileName=$env:SEVENZIP
    $start.Arguments=($Arguments | ForEach-Object {'"'+$_+'"'}) -join ' '
    $start.UseShellExecute=$false
    $start.CreateNoWindow=$true
    $p=[Diagnostics.Process]::Start($start)
    try {
        if (-not $p.WaitForExit(120000)) {$p.Kill();throw '7-Zip timed out.'}
        if ($p.ExitCode -ne 0) {throw "7-Zip failed ($($p.ExitCode)). Check package and free space."}
    } finally {$p.Dispose()}
}
# 更新指定首选项，保留其他设置；空值表示删除该项。
function SetPref([string]$Path,[string]$Name,$Value) {
    $text=if(Test-Path -LiteralPath $Path){[IO.File]::ReadAllText($Path)}else{''}
    $pattern='(?m)^\s*user_pref\("'+[regex]::Escape($Name)+'",[^\r\n]*\);[^\r\n]*\r?\n?'
    $text=[regex]::Replace($text,$pattern,'')
    if($null -ne $Value){$text=$text.TrimEnd()+"`r`nuser_pref(`"$Name`", $(ConvertTo-Json -InputObject $Value -Compress));`r`n"}
    [IO.File]::WriteAllText($Path,$text,$utf8)
}
# 从 WinBox 下载目录读取扩展清单，按包内身份和数字版本选择文件，不依赖外部文件名。
function FindExtensions {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $app=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
    $downloads=Join-Path $env:USERPROFILE ('Downloads\winbox'+[char]0x4e0b+[char]0x8f7d)
    $ini=Join-Path $app 'config\download.ini'
    if(Test-Path -LiteralPath $ini){
        $m=[regex]::Match([IO.File]::ReadAllText($ini),'(?m)^\s*download_dir\s*=\s*(.+?)\s*$')
        if($m.Success){$downloads=$m.Groups[1].Value.Trim().Replace('{APP_DIR}',$app).Replace('{USER_HOME}',$env:USERPROFILE).Replace('{USER_DOWNLOADS}',(Join-Path $env:USERPROFILE 'Downloads')).Replace('{USER_DESKTOP}',[Environment]::GetFolderPath('Desktop'))}
    }
    $label=-join([char[]](0x706b,0x72d0,0x6269,0x5c55))
    $candidates=@((Join-Path $downloads ($label+(-join([char[]](0x5408,0x96c6))))),(Join-Path $downloads $label))
    $ids=@('jid1-MnnxcxisBPnSXQ@jetpack','uBlock0@raymondhill.net','{73a6fe31-595d-460b-a920-fcc0f8843232}','{531906d3-e22f-4a6c-a102-8057b88a1a63}','{a6c4a591-f1b2-4f03-b3ff-767e5bedf4e7}','fdm_ffext2@freedownloadmanager.org','mozilla_cc3@internetdownloadmanager.com','{036a55b4-5e72-4d05-a06c-cba2dfcc134a}','{a9cb10b9-75e9-45c3-8194-d3b2c25bb6a2}')
    $found=@{}
    foreach($dir in $candidates){
        if(-not(Test-Path -LiteralPath $dir -PathType Container)){continue}
        foreach($file in Get-ChildItem -LiteralPath $dir -Filter '*.xpi' -File -Recurse){
            $zip=$null
            try{
                $zip=[IO.Compression.ZipFile]::OpenRead($file.FullName)
                $entry=$zip.GetEntry('manifest.json')
                if(-not $entry -or $entry.Length -gt 1048576){throw 'manifest.json missing or too large'}
                $reader=New-Object IO.StreamReader($entry.Open())
                try{$manifest=$reader.ReadToEnd()|ConvertFrom-Json}finally{$reader.Dispose()}
                $id=$manifest.browser_specific_settings.gecko.id
                if(-not $id){$id=$manifest.applications.gecko.id}
                if($id -notin $ids){continue}
                $key=([regex]::Matches([string]$manifest.version,'\d+')|ForEach-Object{([long]$_.Value).ToString('D12')}) -join '.'
                if(-not $found.ContainsKey($id) -or [string]::CompareOrdinal($key,$found[$id].Key) -gt 0){$found[$id]=@{Path=$file.FullName;Key=$key}}
            }catch{Write-Warning "Skipping extension $($file.Name): $_"}finally{if($zip){$zip.Dispose()}}
        }
    }
    if($found.Count -eq 0){Write-Host ([string]::Concat([char[]]@(0x672A,0x627E,0x5230,0x706B,0x72D0,0x6269,0x5C55,0xFF0C,0x5C06,0x8DF3,0x8FC7,0x6269,0x5C55,0x5B89,0x88C5,0x3002)))}
    return $found
}
# 有效旧代理直接沿用；没有时限时输入，未完成输入则使用默认值。
function ReadProxy {
    $prefs=Join-Path $env:TOR_PROFILE 'prefs.js'
    $address='';$port=0;$enabled=$true
    if(Test-Path -LiteralPath $prefs){
        $text=[IO.File]::ReadAllText($prefs)
        $a=[regex]::Matches($text,'(?m)^user_pref\("torbrowser\.settings\.proxy\.address",\s*"([^"\r\n]+)"\);')
        $p=[regex]::Matches($text,'(?m)^user_pref\("torbrowser\.settings\.proxy\.port",\s*(\d+)\);')
        if($a.Count -and $p.Count){$address=$a[$a.Count-1].Groups[1].Value;[void][int]::TryParse($p[$p.Count-1].Groups[1].Value,[ref]$port)}
        $e=[regex]::Matches($text,'(?m)^user_pref\("torbrowser\.settings\.proxy\.enabled",\s*(true|false)\);')
        if($e.Count){$enabled=$e[$e.Count-1].Groups[1].Value -eq 'true'}
    }
    if(-not $address -or $port -lt 1 -or $port -gt 65535 -or $address -notmatch '^[A-Za-z0-9.:-]+$'){
        $address='127.0.0.1';$port=8228;$enabled=$true
        Write-Host ([string]::Concat([char[]]@(0x672A,0x627E,0x5230,0x539F,0x4EE3,0x7406,0x8BBE,0x7F6E,0x3002,0x8BF7,0x8F93,0x5165,0x4EE3,0x7406,0x5730,0x5740,0x548C,0x7AEF,0x53E3,0xFF0C,0x683C,0x5F0F,0xFF1A))+ ' address:port')
        Write-Host ([string]::Concat([char[]]@(0x4F8B,0x5982,0xFF1A))+'127.0.0.1:8228 '+[string]::Concat([char[]]@(0x6216))+ ' 192.168.1.10:8080')
        Write-Host ([string]::Concat([char[]]@(0x8F93,0x5165,0x540E,0x6309,0x56DE,0x8F66,0xFF1B,0x7559,0x7A7A,0x6216,0x0033,0x0030,0x79D2,0x672A,0x5B8C,0x6210,0x8F93,0x5165,0x65F6,0x9ED8,0x8BA4,0x4F7F,0x7528))+ ' 127.0.0.1:8228')
        if(-not [Console]::IsInputRedirected){
            $watch=[Diagnostics.Stopwatch]::StartNew()
            $inputText=New-Object Text.StringBuilder
            [Console]::Write('> ')
            while($watch.ElapsedMilliseconds -lt 30000){
                if(-not [Console]::KeyAvailable){Start-Sleep -Milliseconds 50;continue}
                $key=[Console]::ReadKey($true)
                if($key.Key -eq [ConsoleKey]::Enter){
                    [Console]::WriteLine()
                    $value=$inputText.ToString().Trim()
                    if(-not $value){break}
                    $match=[regex]::Match($value,'^([A-Za-z0-9.-]+):([0-9]{1,5})$')
                    $candidatePort=0
                    if($match.Success -and [int]::TryParse($match.Groups[2].Value,[ref]$candidatePort) -and $candidatePort -ge 1 -and $candidatePort -le 65535){
                        $address=$match.Groups[1].Value;$port=$candidatePort;break
                    }
                    Write-Host ([string]::Concat([char[]]@(0x683C,0x5F0F,0x6216,0x7AEF,0x53E3,0x65E0,0x6548,0xFF0C,0x8BF7,0x6309,0x793A,0x4F8B,0x91CD,0x65B0,0x8F93,0x5165,0x3002)))
                    [void]$inputText.Clear();[Console]::Write('> ');continue
                }
                if($key.Key -eq [ConsoleKey]::Backspace){
                    if($inputText.Length -gt 0){$inputText.Length--;[Console]::Write("`b `b")}
                }elseif(-not [char]::IsControl($key.KeyChar) -and $inputText.Length -lt 253){
                    [void]$inputText.Append($key.KeyChar);[Console]::Write($key.KeyChar)
                }
            }
            if($watch.ElapsedMilliseconds -ge 30000){[Console]::WriteLine()}
            $watch.Stop()
        }
        Write-Host (([string]::Concat([char[]]@(0x4F7F,0x7528,0x4EE3,0x7406,0xFF1A)))+"${address}:$port")
    }
    [IO.File]::WriteAllText((Join-Path $work 'tor-proxy.json'),(@{Address=$address;Port=$port;Enabled=$enabled}|ConvertTo-Json),$utf8)
}
try{
    if(-not(Test-Path -LiteralPath $env:SEVENZIP -PathType Leaf)){throw 'WinBox 7-Zip is missing.'}
    $preset=Join-Path $PSScriptRoot ('browser_presets\'+$kind.ToLowerInvariant()+'.7z')
    switch($Action){
        Cleanup {
            foreach($name in @('package','tools','bookmark-backup')){
                $path=Join-Path $work $name
                if(Test-Path -LiteralPath $path){Remove-Item -LiteralPath $path -Recurse -Force}
            }
        }
        Check {Run7z @('t','-bso0','-bsp0',$preset)}
        Stage {
            Run7z @('t','-bso0','-bsp0',$preset)
            if($kind -eq 'Firefox'){$null=FindExtensions}
            $stage=Join-Path $work 'package'
            if(Test-Path -LiteralPath $stage){throw "Staging directory exists: $stage. Use a new update workspace."}
            $progress=if($kind -eq 'Tor'){'-bsp1'}else{'-bsp0'}
            Run7z @('x','-y','-bso0',$progress,$env:WINBOX_PACKAGE,('-o'+$stage))
            $relative=if($kind -eq 'Firefox'){'core\firefox.exe'}else{'Browser\firefox.exe'}
            $exe=Join-Path $stage $relative
            if(-not(Test-Path -LiteralPath $exe -PathType Leaf)){throw "Package is missing $relative. Old browser is unchanged."}
            $stream=[IO.File]::OpenRead($exe)
            try{
                $reader=New-Object IO.BinaryReader($stream)
                if($reader.ReadUInt16() -ne 0x5a4d){throw 'Invalid MZ header.'}
                $stream.Position=0x3c;$offset=$reader.ReadUInt32();$stream.Position=$offset
                if($reader.ReadUInt32() -ne 0x00004550){throw 'Invalid PE header.'}
                if($reader.ReadUInt16() -eq 0x8664 -and -not[Environment]::Is64BitOperatingSystem){throw '64-bit browser cannot run on 32-bit Windows.'}
            }finally{$stream.Dispose()}
        }
        ExpandPreset {
            $target=if($kind -eq 'Firefox'){$env:FIREFOX_CONFIG}else{$env:TOR_DATA}
            Run7z @('x','-y','-bso0','-bsp0',$preset,('-o'+$target))
            $tools=Join-Path $work 'tools'
            Run7z @('x','-y','-bso0','-bsp0',(Join-Path $target 'sed.zip'),('-o'+$tools))
            if(-not(Test-Path -LiteralPath (Join-Path $tools 'sed.exe'))){throw 'Preset is missing sed.exe.'}
            Remove-Item -LiteralPath (Join-Path $target 'sed.zip')
            if($kind -eq 'Firefox'){
                foreach($file in @('user.js','user_wj.js','user_vpn.js')){
                    foreach($name in @('javascript.options.baselinejit','javascript.options.ion','javascript.options.native_regexp','javascript.options.wasm','javascript.options.wasm_baselinejit')){SetPref (Join-Path $target $file) $name $true}
                }
            }
        }
        Extensions {
            $found=FindExtensions;$target=Join-Path $env:FIREFOX_CONFIG 'Profile_P1\extensions'
            [void][IO.Directory]::CreateDirectory($target)
            foreach($id in $found.Keys){[IO.File]::Copy($found[$id].Path,(Join-Path $target ($id+'.xpi')),$true)}
            Write-Host "Installed $($found.Count) Firefox extensions from WinBox downloads."
        }
        ReadProxy {ReadProxy}
        ApplyProxy {
            $data=[IO.File]::ReadAllText((Join-Path $work 'tor-proxy.json'))|ConvertFrom-Json
            $prefs=Join-Path $env:TOR_PROFILE 'prefs.js'
            SetPref $prefs 'torbrowser.settings.proxy.enabled' ([bool]$data.Enabled)
            SetPref $prefs 'torbrowser.settings.proxy.address' $(if($data.Enabled){[string]$data.Address}else{$null})
            SetPref $prefs 'torbrowser.settings.proxy.port' $(if($data.Enabled){[int]$data.Port}else{$null})
            foreach($path in @((Join-Path $env:TOR_DATA '..\Tor\torrc'),(Join-Path $env:TOR_BROWSER 'TorBrowser\Tor\torrc-defaults'))){
                $text=[IO.File]::ReadAllText($path)
                $text=[regex]::Replace($text,'(?m)^\s*(?:HTTPSProxy|HTTPSProxyAuthenticator|Socks4Proxy|Socks5Proxy)\s+[^\r\n]*\r?\n?','')
                if($data.Enabled){$text=$text.TrimEnd()+"`r`nHTTPSProxy $($data.Address):$($data.Port)`r`n"}
                [IO.File]::WriteAllText($path,$text,$utf8)
            }
        }
    }
    exit 0
}catch{Write-Error -ErrorAction Continue "Browser update [$Action]: $_";exit 1}