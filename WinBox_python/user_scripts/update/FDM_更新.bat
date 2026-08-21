@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
if /i "%~1"=="--winbox-self-test" (
    if exist "%~dp0..\..\bin\7zip\7z.exe" (
        echo {"success":true,"self_test":true}
        exit /b 0
    )
    echo {"success":false,"error":"WinBox bundled 7-Zip is missing"}
    exit /b 1
)

rem FDM 更新脚本（基于旧工具箱脚本适配 WinBox）
rem 功能：静默安装（简体中文） + 预配置数据库恢复
rem 参数: %1=下载文件路径(安装包) %2=安装目录 %3=目标目录 %4=软件名称
rem FDM 使用 Inno Setup 安装器，静默参数为 /VERYSILENT

set "SOFTWARE_NAME=FDM"
set "INSTALL_DIR=%~2"
set "INSTALLER=%~1"
set "WORK_DIR=%~5"
if "!WORK_DIR!"=="." set "WORK_DIR="
if not defined WORK_DIR set "WORK_DIR=%LOCALAPPDATA%\WinBox\update-work\FDM_%RANDOM%%RANDOM%"
if not exist "!WORK_DIR!\" md "!WORK_DIR!" >nul 2>nul
if not exist "!WORK_DIR!\" ( echo WinBox update workspace unavailable: !WORK_DIR! & exit /b 1 )
call :find7z
if not defined SEVEN_ZIP ( echo 7-Zip is required for FDM default database setup. Install 7-Zip or add 7z.exe to PATH. & exit /b 1 )


rem 如果安装目录为空或占位符，不使用自定义目录
if "!INSTALL_DIR!"=="." set "INSTALL_DIR="

rem 检查 7z 是否安装（解压预配置数据库需要）
rem 检查安装包是否存在
if not defined INSTALLER (
    echo 未指定下载文件
    exit /b 1
)
if not exist "!INSTALLER!" (
    echo 安装包不存在：!INSTALLER!
    exit /b 1
)

rem 从文件名检测架构
echo !INSTALLER! | findstr /i "x86" >nul 2>&1
if !errorlevel!==0 (
    set "ARCH=x86"
) else (
    set "ARCH=x64"
)
echo 检测到架构: !ARCH!

rem 如果用户没有 FDM 数据库文件，解压预配置的数据库
if not exist "%userprofile%\AppData\Local\Softdeluxe\Free Download Manager\db.sqlite" call :exdb

rem 执行静默安装（Inno Setup 标志 + 简体中文）
echo 开始安装 FDM...
if defined INSTALL_DIR (
    start /wait "" "!INSTALLER!" /VERYSILENT /SUPPRESSMSGBOXES /NOCANCEL /NORESTART /LANG=chinesesimplified /DIR="!INSTALL_DIR!"
) else (
    start /wait "" "!INSTALLER!" /VERYSILENT /SUPPRESSMSGBOXES /NOCANCEL /NORESTART /LANG=chinesesimplified
)
if !errorlevel! neq 0 (
    echo FDM 安装失败
    exit /b 1
)
echo FDM 安装完成，开始配置...

rem 恢复预配置数据库文件
if exist "!WORK_DIR!\db.sqlite" (
    echo.
    echo 未检测到 FDM 数据库文件，正在使用预配置数据库文件（包含 socks127.0.0.1:9150 代理配置）
    echo 如需修改代理设置，请稍后手动在 FDM 中修改
    if not exist "%userprofile%\AppData\Local\Softdeluxe\Free Download Manager\" (
        md "%userprofile%\AppData\Local\Softdeluxe\Free Download Manager\" >nul 2>nul
    )
    xcopy "!WORK_DIR!\db.sqlite" "%userprofile%\AppData\Local\Softdeluxe\Free Download Manager\" /f /r /y >nul 2>nul
    del "!WORK_DIR!\db.sqlite" >nul 2>nul
)

echo.
echo FDM 更新完成
exit /b 0

:find7z
set "SEVEN_ZIP="
if exist "%~dp0..\..\bin\7zip\7z.exe" set "SEVEN_ZIP=%~dp0..\..\bin\7zip\7z.exe"
if not defined SEVEN_ZIP for /f "delims=" %%Z in ('where 7z.exe 2^>nul') do if not defined SEVEN_ZIP set "SEVEN_ZIP=%%Z"
goto :eof

:exdb
where certutil.exe >nul 2>nul || ( echo certutil.exe is required for FDM default database setup. & exit /b 1 )
(
echo -----BEGIN CERTIFICATE-----
echo N3q8ryccAAT+5qovGxAAAAAAAABaAAAAAAAAAFXc/rjib/8QE10AKZRFnWDIGfgm
echo ZIiOJv4xlf3Hh4AGl7vsf6gFqtTExqawsN01sdF4F6aqCAXFBvPaGLznXid2lHdU
echo wEzU+SyyBTgYf6xXf8QLf4kdZIfMysitgLCYsRr+DBxptCZ0SCB3P0eRzhNL5i7R
echo zdEf4xbjCLUhAYWJDMCWtw+DKDnIRDoY7AhNxm5Pyu5i/JsOKmvxvtQUHHmeuhK2
echo vp7ecCLnMcHcHpo2jwHdWB4IhJI0ns2FEOPLCahRN7K1+1emFjNudXKO1dH1El/h
echo XFYqCw9GF0BmDXHAdSs+Br0259oxXTZwUmr9w973NiGgugIsU+C2iXJKPg6y4pQu
echo udhUHHklh1/GEmT8+844h5cZ6UfCbf4QDAyMbeimRTt8mRepTTGZ0/3IOuQsQXda
echo KSXpLLF09XdVur8WmqC+1jwGg4Vq2zY7bKoQy24UwIs+gQol2kSqGWJ+cPF4so50
echo x7csR2ahkfFHhrulTVX+KyloY6kgGDnv0bfGip7Qnf7TuEBneoWFTouWTqKmE2C5
echo bsBDJ5+FyY0OinPSkex3KVgPxe7XEfqormGIfI7x7PIWTQIJ1gdnBQkM0sD/rOSi
echo emmtFMI3+sDd9lWuq6mh0hQM+SAdRFMiD7lXlfQvX6uyb2yScD8zj42vu5rG1OxR
echo jbeEt8a572U15TIzH5xq2unrV1YTvA8iGu0Ww+fPeSWwAYS6Kqx6KUQy3L814hu5
echo /tC91P/HQbKyAgNyLjyi+mxWAdaUZ/z7QSOxDmgN7Nq1uuTSYZN8KCOAxB6rojr6
echo c5ogv+CqisUTfTrxhBnqpSbq7fzsKja8eOFuUjYEshFT3pBZWtSmHkKeVR+5M+Vn
echo EAnbzOh5Z3tKNJlb4E9wqyyYXvEYkTRiyF+axIXtPxERY8Ycr9J//Uh7a6YMxB3D
echo 0YCw1792GdCRqb01QhiOy+kZm1wtc+gzo2Zrr+BzxzN2QECmRO0fBMAhDMd4CVEr
echo OAiG76LNxPuEyO0gj9XjE1DISSwF4j/daJmaLBN67fRXe8pgVe/kG695/VOrAzZV
echo lHrdm48CBVmKUvIfMwQ4NbRMmvlkDnfbmhZnsDIlRQUbhDsXaQ7wHFBfGP4hJJVP
echo 2Zd6gQnDEl1VCBiaAlnRWVfAD13PDOv7VrJy2X6XZob5ZevAJTZG9Gkcnwuznnvx
echo gqJArLffUkuEX/1RqwxD3U3prmI0GzyA033wAds/5JrWhVpPyKA5qPviAgRjkpEN
echo xYqoua+dH6YfsQO4d5Q6KT0fvbs2Lar4PwvgFsnXgb0/pAmlKt7gNNfWZfvXJpal
echo ZcFAoNtZY1/cbV1gSQEe6wVu+kvaOH2NXU/xonassC/Vw8u9JbxoaIahIEow9xHp
echo WxE5tJ/2hlapv3w/HBGNyJQJl9uRZd0kDIgR/letaiO38AyyA9euIpCg9KcfpOxh
echo X7Xfe1D8STBhjC4qZZzGGjWYtyl8DfDES2qImAfIyxN1yLb8zm4hsNXnYwLQNAbn
echo aqDtccq8FDeNVMR7DRGRVN3zdT9Swpz5R+lTI+idPV20NAo9E4ivyMcSShMptnSl
echo DA8aZHZsYu6aZspxw0PnyvUFtD8138HAIoMf8UCvwouDLo2hT9JehJxZQGf7vSim
echo icaU8jEos0FhY1lACpSCCBJLgCP0I6I9Vt7X2phQxl7jJVCqkMRmo6iWD9owj6yF
echo tBiFVHSdURm/udh0zjQM723KrHl9FddTfyWgyAEv29OXSOmBIumCbDkOQlU2gomW
echo AzzlS57BkmD6VaJC2lzCBGo0utC90XTOeNmogrOBMhU6tpM4QTYAs8LfCt/Un7rg
echo N6QY5gkHhXLk7x2VXjGDCYWxi7aWG5/x0BplagYIHaqUKMKCzCGaqnGjOJLpkoZt
echo vYHJbOQE/cgTMeEfjViuL9LMLRSguZJjiAMdZ+esKsioDWYRudt7XCzstUgZeW8S
echo CpS0WTR18Cpy3GdjbK1RcDyi9HOpLMsv5Xk664AtRgaI3NYwlxH0J57MhX72QTCC
echo 1+QCho0lNIyeppcqvSTE5qsp5Vv+IOJ5vmvjchCAbff2St0OLy0JXTJh6CoN2232
echo y45aMMKACbDPfgEklU/5rhsqeQBW1txMHDHmTG0Q+d533Kjwefrco9HywB1MiNN6
echo ty6vzyBbDuEFIEn2ktKH4l+2tdcUO5vpn9MIJ0NYuw/GhJQ7mO6ibUSmwCH7s7MQ
echo NP07RIHFf7pohLMjzg4t1Iq9jjV+XS98lGOmVH3Gk+rWS7CuaxyUat/ypl0zJF1D
echo ZwOFHkfmYyp1Wb59wZrdXDg6D+bfM6xoxHtGrOF0o+uGPeT/7CzKymZhApnewF1j
echo qRiGdPPDEAAeYmvJSm40VkksdA2NXAHt93Wp34k0pt9TDJy+3rjOBtWo9LpMyTOw
echo JXqqdd7yQ32EhxPnsbrUi5sWrjqF5kqEKBsJE6b6RP5cEOTY+ZF0q1/8H84JGRd0
echo dxDe78uyh3ZmtmD6UY/ZGdGCPHHwx59BI70UzCs7mNR8xwzuWku2wPHzkdK0K+uu
echo lbGb98cGSlEQQTyJ9aXTYmEJx+tBvfqA2/AjeEdKAUbdCNn+NZyqFOCE7+HsR5h7
echo MBFT/A8k2qAGHquA+SPxpYbwiwtyixEzlf1nGwu4Jr0LeJpuxMT0EkE2zKz9ooPw
echo knCmUkb1/iWVMfyk2j1bL4nL2X0m4BpeWnopLUVOMaoQ73km50V/5l9hweULDnLL
echo iqOpuco9E7G2Ou+LtLcd2cAUBmFleLel02KC9wMFHh2tnx/4EuJbC9j7Ch1qYvR3
echo ptkw/Ja+IT173ArPvWfeKB9nKVRS5o7lim7FEVtFVeJzJ/R3ZQMsrbn3Uy/2MAn6
echo IxffCBofICCx5o+Gmxk7gbbSGCt3CPKLhuo6t9vOoP76FuYYIv5Yqu9WwxgKs7K4
echo D2hxdKyBjzJhKV+gaSd5JH6qz5k4nTXeXduvGUJyDNf5hoqPMYneXg57X0rp/DKQ
echo g1D4RQVuo83G5wxVrKXwfwVJdDI8OaI5ZmBYdp+Vk19M3rDL8uP6oHIwf9qjhmzs
echo Gbom9VJDaodvkL0iJy+zf1WUaT8V2DOsNMhDk2s7fD1UKdEx2nuwtQ75ruQhLgS7
echo fIIQHw+GYkZyPgKOQLrgBgDEJbkWeqTiz6mubg3BPIJ6SrM/v9xK83ptWg9BrggU
echo K0N++0rTZdMADHk76gsoEQCSlQZpTNIPnx1yb7Zxu7QY+iK/DoMTubzo4ZJZimdw
echo 0i+TmBPl4UHbPGT9+RNyGR8yCLrAmL2073v9A8LjNYIV7NlWnfVrj4PAsBGOpwK+
echo 8rlb5U+NItDe6DzTZmUaG9Y21h431VAA/iza0R3+9iOEj5EBoz2Qv0A4O3wARd0f
echo GLvGk4pFtnYwMvUiDwatD8y7CDC26dpPKuRJJ0/1b743Ul3AQWEXDI+xdl9Exvz6
echo ex9x3oqa0NQvjaYhvp5Iuh5o+yz1ozuqF+ImAiV0P++KQFRuSIPPxkf92Xh3fjHS
echo ++ZSC9XBpfcK37/gWMWyfGaBMf0PN1xidM38zRGSU/jZfKdCqJ09FGWO3/kXlprZ
echo gbbGF1wq6ALJ/uTRDboVkTp3/0BjMXtbmQAFay97TAX5OjIWupO+LOfKYVhS6yPT
echo jDvIMREikqfORcSoqtRM4E6slO2c2lAXCrYfgJ2wWb0XoeDZ/JFOXUWcP9zyjXWt
echo mJhxd9TA5li8OVD1ZN8jfVf7QAwzBITckpfxvYVlgfkOYKEKQgbuXb1/l9BloPn+
echo kHAzoU6MCLh+uR01htZZrelr46zs3JPLAHXfPNYTaFrugLntc35vu2+Az7VxFgf5
echo vJ2xmKGQtsDDynr0Q/SXN2bDyh/jTRy1M9wcYd/0ThtIRon1nuow04nDarPccsav
echo c6yi0A4FwAwel/Bspqdk3zWTmTs4eGKIzAGCuCw8t2sdC7u4XWITEaXJQMKIn9i4
echo F/tQX3pgkIRGUg7oHGLlAFirl1q5birv1mNIFL3iA3fujkA1ta3+L7BgTWcPkjRF
echo q1HK2oVVSYzygffApwNn//p5mPq2TJjotntgUOQgaaN+rVyEtODt5/pQeYadCfBx
echo duE2cjmB+ARX3y3HQGpGRCy7egROKwNjU6412YBxWAf28BYzIaf2t//pHK5YW4bP
echo S25FOJQQEcV8P8RbhD8BJz6XD7xzNqapuk70aAsIcp802KBAQkLgquvpI+tV8O2W
echo vSnQpS9k8F1RmzOF9VA7F81PwjyKtMjOml+GGmuVDm1PLJ+9WAX0WIgHv43YOOAB
echo AphkCZiJrqdEf5F8bqQgNuDJggutMK3oqQXTf2YlJbxrY0ji047aWZWWr0JlbnIl
echo EVFPZLE6UzVZhjKlW7K8ESZjm/NL1cM+Kk11h6LHAtv+aBb6Hu45mj0zV/S28QSo
echo icXdO/UYV4fMHJ8QUSzJP9TwaoUsNVqXX3nqepkCkfuk6LoTpX1Af2XnXs8PIiQw
echo 6OUouFP5e5tfug3waOJeMcbBREg/u+md+smfi7kePfRziCiah/5zWmHk2C+kD8cD
echo q2+Gl/pptvNYzrWpmzTYeTGm/3r3PCpf8yIKkbX5wjk8HX0BNvcR1PYaBFpEukbU
echo veusnJKmEFbDQ1D01J8DWRYW5RPSomdGuz7wAbiRtuUKf+Vo4vxzGBzlVxwBqSwV
echo PnGH4AJzD0Z9iHkhZB+v6ZjAyPX2Av7Ey2GYihLUhz+k7SZVkyfhTLfFLpKMo/ys
echo fHOGNyodCvpjDr+JHnt5nSsODl+zTY8GwODFnfoMcabKUkwNkiCvoSGgpxdd2W30
echo SBC0M28AX5VNBm80wl1qPvMsYwHW65UNsMof9ylb0wJL/6NoBS6o2gWVX2o4pTH0
echo 4BcWVG3uHMR1jPll/xWu+mNSFmJyzCenUuPhDvmhO5b18uemW2Vk+YCi24IRlTuB
echo Iv4J9okI8PBpG+pIlzacTxNhTguVYaTk4OHthbyLpyOAdU0mXK17TdXuLFewk+yh
echo UCpKVVJk5sUGuIbP06X+dw8cweAFLaQDBk8qSBdlbAYVOshSujBe6gHFb1SFyNuQ
echo uA7LcNEYGGff+wGjE4wdbzBwHauq8XzMoG/Q/Ell4f23QPE12pvr2o2X1LPF3Jp8
echo 8pZeyhWo4G9fY+GmZpe7x5X57oPQ1kMAeE1WZsKlMdksuI5MKfE5lDihhNcVuCVw
echo HafzbGcg+8tADZNu98poAeSZBOaM/j6iRDAUy23wh6EZfzOa0kPXtkdXWc2NwK3b
echo 1tkeGwHRXyd8MuX96+TbVFImYLMxAoa4u0/q2Sqq3GqZC7LiVhPoKvrj55dn8pcm
echo c2kfUTz4+qH5yZwmGMu6Av5UwJe+LywF9pe+J/5mFmSZcGOWgRQ/k6pMyZ9unq2e
echo 6IKSYyGYHm6o6dpGh0wsHQZM6i46SWg6pKLNo1f9Lkih49dq7FsUpmz0S+HJRhPQ
echo oop9wsc2UpOK0f9xhQu41lwl68guR9AYZOlAlCGDlOPiluJh0+/Yva78CTqghzsc
echo 466iGgBvrwrCzNsihktq1824LvcafI7+XAoAAQQGAAEJkBsABwsBAAEhIQELDMIA
echo cAAICgEJcC5cAAAFARkJAAAAAAAAAAAAERUAZABiAC4AcwBxAGwAaQB0AGUAAAAU
echo CgEAhQ0X/kaB2QEVBgEAIAAAAAAA
echo -----END CERTIFICATE-----
)> "!WORK_DIR!\temp.b64"
certutil -decode "!WORK_DIR!\temp.b64" "!WORK_DIR!\temp.7z" >nul 2>nul
"!SEVEN_ZIP!" x -Y "!WORK_DIR!\temp.7z" -O"!WORK_DIR!" >nul 2>nul
del /q "!WORK_DIR!\temp*" >nul 2>nul
goto :eof
