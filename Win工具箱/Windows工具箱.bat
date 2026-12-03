<!-- ::
@echo OFF
title %~n0 & color 0a
PUSHD %~dp0 & CD /d %~dp0

start "" /b mshta.exe "%~F0"
goto :EOF
-->
<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01//EN" "http://www.w3.org/TR/html4/strict.dtd">
<html lang="zh-CN">
<head>
    <meta http-equiv="Content-Type" content="text/html; charset=GB2312" />
    <meta http-equiv="X-UA-Compatible" content="IE=9" />
    <meta name="viewport" content="width=device-width, user-scalable=yes, initial-scale=1.0, maximum-scale=1.0, minimum-scale=1.0">
    <!-- 上述3个meta标签*必须*放在最前面，任何其他内容都*必须*跟随其后！ -->
    <title id="title"></title>
<!--
【1】<HTA:APPLICATION>元素必须全大写，其中的APPLICATION不可少；它拥有一些属性【它们是只读的】，用以来控制HTA进程和窗口的一些特性所有允许的值：
Thick    粗边框
Dialog    对话框【大小不可调整】
None    无边框【无标题栏】
Thin    窄边框
【4】borderSytle:enum=>设置HTA窗口的边框风格，默认值是Normal
所有允许的值：
Normal    普通
Complex    凹凸格式组合边框
Raised    凸出的3D边框
Static    3D边框格式
Sunken    凹进的3D边框
【5】caption:Yes/No=>设置HTA窗口是否显示标题，默认值为Yes
【6】commandLine:string=>此属性保存了HTA程序的启动参数【无法通过在<HTA:APPLICATION>元素中设置来定义，是受调用传递的参数控制的】，参数可以在Script块中通过<Id>.commandLine来引用，如本程序则是Test.commandLine。它的各个参数之间以空格分隔；包含空格的参数请在调用时，用引号引起来，否则会被当成多个参数；第一个参数总是HTA程序的文件路径；其参数需要自己手动解析；因为这个属性的存在，你可以方便地使用JS/VBS总调用各种HTA界面，而后通过window.onunload来记录下结果，以方便总调程序获取HTA交互结果
【7】contextMenu:Yes/No=>是否显示右键上下文菜单
【8】icon:stirng=>设置应用程序的图标文件路径，须是有效的ico图标文件，如icon="c:/a.ico"
【9】innerBorder:Yes/No=>是否显示内部边框的3D边界
【10】navigable:Yes/No=>是否在本窗口加载新navigate(url)的链接，当navigable=Yes时，window.navigate(url)方法加载的页面将在本HTA窗口中加载，而不是新的浏览器页面
【11】maximizeButton:Yes/No=>是否显示最大化按钮，默认值Yes
【12】minimizeButton:Yes/No=>是否显示最小化按钮，默认值Yes
【13】scroll:Yes/No=>是否在页面右侧显示垂直滚动条，默认值是Yes
【14】scrollFlat:Yes/No=>设置滚动条是3D(No)或者平面的(Yes)
【15】selection:Yes/No=>设置内容是否可以被鼠标或键盘选中
【16】showInTaskbar:Yes/No=>是否在任务栏显示任务图标，默认值Yes
【17】singleInstance:Yes/No=>是否同时只允许有一个运行实例【进程】，默认值No。当第二次启动同一个HTA程序时, mshta.exe通过上面applicaitonName来区分是否名称已占用
【18】sysMenu:Yes/No=>是否允许显示标题栏右键菜单，默认值是Yes
【19】version:string=>设置应用程序的版本，如"1.0"，默认值为""
【20】windowState:enum=>设置HTA窗口的显示类型，默认值为Normal
所有允许的值：
Normal      常规
Minimize    最小化
Maximize    最大化
-->
    <script language="JavaScript">
        // 在 HTA:APPLICATION 解析前先按配置调整窗口，避免默认大窗口闪现。
        (function () {
            try {
                var fso = new ActiveXObject("Scripting.FileSystemObject");
                var pathname = window.location.pathname;
                var parts = pathname.split("\\");
                var directoryPath = pathname.replace(parts[parts.length - 1], "");
                var configFile = directoryPath + "/config.ini";
                if (!fso.FileExists(configFile)) { return; }
                var file = fso.OpenTextFile(configFile, 1);
                var content = file.ReadAll();
                file.Close();
                var lines = content.split(/\r?\n/);
                var width = 0;
                var height = 0;
                var os = "";
                for (var i = 0; i < lines.length; i++) {
                    var separator = lines[i].indexOf("=");
                    if (separator < 0) { continue; }
                    var key = lines[i].substring(0, separator).trim();
                    var value = lines[i].substring(separator + 1).trim();
                    if (key === "width") { width = parseInt(value, 10); }
                    if (key === "height") { height = parseInt(value, 10); }
                    if (key === "os") { os = value; }
                }
                window.__initialOs = os;
                document.documentElement.className = os === "主机" ? "mode-host" : "mode-vm";
                if (width > 0 && height > 0) {
                    window.resizeTo(width, height);
                    window.moveTo((screen.width - width) / 2, (screen.height - height) / 2);
                }
            } catch (error) {}
        }());
    </script>
    <HTA:APPLICATION
        id="hta"
        applicationName="Windows工具箱"
        border="Thin"
        borderSytle="normal"
        caption="yes"
        commandLine=""
        contextMenu="yes"
        icon="C:/Windows/System32/WSCollect.exe"
        innerBorder="no"
        navigable="no"
        maximizeButton="yes"
        minimizeButton="yes"
        resizable="yes"
        scroll="yes"
        scrollFlat="no"
        selection="no"
        showInTaskbar="yes"
        singleInstance="yes"
        sysMenu="yes"
        version="4.4.5"
        windowState="normal"
    >
    <style>
        /* IE9兼容样式 - 避免使用CSS变量 */
        body {
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            margin: 0;
            padding: 0;
            background: #ffffff;
            color: #212529;
            transition: background-color 0.3s ease, color 0.3s ease;
        }

        /* 亮色主题样式 */
        .light-theme {
            background: #ffffff;
            color: #212529;
        }

        .light-theme .container {
            background: rgba(255, 255, 255, 0.95);
            box-shadow: 0 4px 20px rgba(0, 0, 0, 0.1);
        }

        .light-theme header {
            background: #ffffff;
            border-bottom: 1px solid #dee2e6;
        }

        .light-theme .slider {
            background-color: #cccccc;
        }

        .light-theme .text {
            background-color: #ececec;
            color: #000000;
        }

        .light-theme aside {
            border-bottom: 1px solid #DEE2E6;
        }

        /* 暗色主题样式 */
        .dark-theme {
            background: #1a1a1a;
            color: #ffffff;
        }

        .dark-theme .container {
            background-color: #2d2d2d;
            box-shadow: 0 4px 20px rgba(0,0,0,0.3);
        }

        .dark-theme header {
            background: #1a1a1a;
            border-bottom: 1px solid #404040;
        }

        .dark-theme .slider {
            background-color: #000000;
        }

        .dark-theme .text {
            background-color: #171717;
            color: #ffffff;
        }

        .dark-theme aside {
            border-bottom: 1px solid #404040;
        }

        /* 通用样式 */
        .container {
            margin: .625rem;
            border-radius: .625rem;
            padding: .625rem;
        }

        ul {
            list-style: none;
        }
        
        header {
            text-align: center;
        }

        header div {
            display: inline-block;
            margin: 0 4%;
            vertical-align: middle;
        }

        header div span {
            vertical-align: middle;
        }

        .switch {
            position: relative;
            display: inline-block;
            width: 3.75rem;
            height: 2.125rem;
            margin: 0 5px;
        }

        .switch input {
            opacity: 0;
            width: 0;
            height: 0;
        }

        .slider {
            position: absolute;
            cursor: pointer;
            top: 0;
            left: 0;
            right: 0;
            bottom: 0;
            transition: background-color 0.4s ease;
            border-radius: 2.125rem;
        }

        .slider:before {
            position: absolute;
            content: "";
            height: 1.625rem;
            width: 1.625rem;
            left: .25rem;
            bottom: .25rem;
            background-color: white;
            transition: transform 0.4s ease;
            border-radius: 50%;
        }

        input[type="checkbox"]:checked + .slider {
            background-color: #007bff;
        }

        input[type="checkbox"]:checked + .slider:before {
            transform: translateX(26px);
        }

        nav ul {
            text-align: center;
            padding: 0;
        }
        
        nav ul li {
            display: inline;
            padding: .625rem 1.875rem;
            margin: 0 .625rem;
            font-size: 120%;
            border: none;
            border-radius: .375rem;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.3s ease;
            position: relative;
            overflow: hidden;
            text-align: center;
            box-shadow: 0 2px 8px rgba(0, 0, 0, 0.15);
            text-shadow: 0 1px 2px rgba(0, 0, 0, 0.2);
        }

        nav ul li:first-child {
            border: 1px solid #28a745;
        }

        nav ul li:nth-child(2) {
            border: 1px solid #007bff;
        }

        nav ul li:nth-child(3) {
            border: 1px solid #545b62;
        }

        nav ul li:nth-child(4) {
            border: 1px solid #e0a800;
        }

        nav ul li:nth-child(5) {
            border: 1px solid #138496;
        }

        nav ul li:nth-child(6) {
            border: 1px solid #c82333;
        }

        nav ul li:first-child:hover,
        nav ul li:nth-child(2):hover,
        nav ul li:nth-child(3):hover,
        nav ul li:nth-child(4):hover,
        nav ul li:nth-child(5):hover,
        nav ul li:nth-child(6):hover,
        section div:first-child button:hover,
        section div:nth-child(2) button:hover,
        section div:nth-child(3) button:hover,
        section div:nth-child(4) button:hover,
        section div:nth-child(5) button:hover,
        section div:nth-child(6) button:hover {
            transform: translateY(-2px);
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.2);
        }

        nav ul li:first-child:active,
        nav ul li:nth-child(2):active,
        nav ul li:nth-child(3):active,
        nav ul li:nth-child(4):active,
        nav ul li:nth-child(5):active,
        nav ul li:nth-child(6):active,
        section div:first-child button:active,
        section div:nth-child(2) button:active,
        section div:nth-child(3) button:active,
        section div:nth-child(4) button:active,
        section div:nth-child(5) button:active,
        section div:nth-child(6) button:active {
            transform: translateY(0);
            box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
            color: #ffffff;
        }

        nav ul li:first-child:active {
            background-color: #28a745;
        }
        nav ul li:nth-child(2):active {
            background-color: #007bff;
        }
        nav ul li:nth-child(3):active {
            background-color: #545b62;
        }
        nav ul li:nth-child(4):active {
            background-color: #e0a800;
        }
        nav ul li:nth-child(5):active {
            background-color: #138496;
        }
        nav ul li:nth-child(6):active {
            background-color: #c82333;
        }

        aside {
            padding: 0 .625rem 0 .625rem;
            margin-bottom: .625rem;
        }

        aside div span {
            display: inline-block;
            vertical-align: middle;
        }

        aside div span:first-child,
        aside ul span:first-child {
            font-size: 1.25rem;
            font-weight: 600;
        }

        aside ul {
            padding: 0;
        }

        aside ul li {
            position: relative;
            display: inline-block;
        }

        aside ul li label {
            margin-bottom: .3125rem;
        }

        aside ul li input {
            width: 10rem;
            margin: 0 1rem 0 0;
            padding: .625rem;
            border: 1px solid #ced4da;
            border-radius: 5px;
            transition: border-color 0.3s ease;
        }

        aside ul li input:focus {
            outline: none;
            border-color: #007bff;
            box-shadow: 0 0 0 2px rgba(0, 123, 255, 0.25);
        }

        /*aside ul li span {
            position: absolute;
            top: 2.6rem;
            left: 1rem;
            font-size: 90%;
            color: #cccccc;
        }*/

        /*按钮*/
        button {
            border: 0;
            text-align: left;
        }
        
        .submit {
            margin: 0 0 0 1rem;
            padding: .625rem .3125rem;
            width: 6rem;
            border-radius: .625rem;
            cursor: pointer;
            font-size: .875rem;
            color: #ffffff;
            transition: all 0.3s ease;
            text-decoration: none;
            display: inline-block;
            text-align: center;
        }
        
        .button {
            margin: .5rem .375rem;
            padding: .625rem .3125rem;
            width: 22.8%;
            min-width: 10.625rem;
            border-radius: .625rem;
            cursor: pointer;
            font-size: .875rem;
            color: #ffffff;
            transition: all 0.3s ease;
            text-decoration: none;
            display: inline-block;
            text-align: center;
        }

        section div:first-child button {
            background-color: #28a745;
        }

        section div:nth-child(2) button {
            background-color: #007bff;
        }
        
        section div:nth-child(3) button {
            background-color: #545b62;
        }
        
        section div:nth-child(4) button {
            background-color: #e0a800;
        }
        
        section div:nth-child(5) button {
            background-color: #138496;
        }
        
        section div:nth-child(6) button {
            background-color: #c82333;
        }

        /* 首次绘制前按配置的系统类型显示，避免先闪出另一模式的界面。 */
        html.mode-host #nav1, html.mode-host #nav2,
        html.mode-host #section1, html.mode-host #section2, html.mode-host #section4, html.mode-host #section5,
        html.mode-host #update-idm, html.mode-host #update-fdm, html.mode-host #update-tor-browser,
        html.mode-host #update-tor, html.mode-host #update-firefox, html.mode-host #simproxy,
        html.mode-host #update-v2rayN, html.mode-host #update-xray, html.mode-host #update-v2ray,
        html.mode-host #update-naive, html.mode-host #update-gost, html.mode-host #update-geph,
        html.mode-host #update-psiphon, html.mode-host #update-freegate, html.mode-host #update-wj,
        html.mode-host #update-vpngate, html.mode-host #update-ssh, html.mode-host #update-sing-box,
        html.mode-host #update-throne, html.mode-host #update-hysteria, html.mode-host #update-mihomo,
        html.mode-host #move4, html.mode-host #cloudflareST-ip, html.mode-host #file-move-vbox,
        html.mode-host #file-move-vm, html.mode-host #clean-virtual-diskspace-v, html.mode-host #clear-idm-time {
            display: none;
        }
        html.mode-host #nav3 { background-color: #545b62; }
        html.mode-host #section3 { display: block; }
        html.mode-vm #nav1 { background-color: #28a745; }
        html.mode-vm #section2, html.mode-vm #section3, html.mode-vm #section4, html.mode-vm #section5,
        html.mode-vm #update-vbox, html.mode-vm #update-vmware, html.mode-vm #update-vpngate,
        html.mode-vm #update-ssh, html.mode-vm #change-mac-and-computer-name, html.mode-vm #change-datetime,
        html.mode-vm #deep-freeze-service, html.mode-vm #clean-virtual-diskspace-z {
            display: none;
        }
        html.mode-vm #section1 { display: block; }
    </style>
</head>
<body class="dark-theme">
    <!-- 头部 -->
    <header class="container">
        <!-- 系统类型 -->
        <div id="os"></div>
        <script language="JavaScript">
            if (window.__initialOs) { document.getElementById("os").innerHTML = window.__initialOs; }
        </script>
        <div id="version"></div>
        <div class="switcher">
            <span>主题：</span>
            <span>亮</span>
            <label class="switch">
                <input type="checkbox" id="theme-toggle">
                <span class="slider"></span>
            </label>
            <span>暗</span>
        </div>
        <div class="switcher">
            <span>字体：</span>
            <span>小</span>
            <label class="switch">
                <input type="checkbox" id="size-toggle">
                <span class="slider"></span>
            </label>
            <span>大</span>
        </div>
    </header>
    <nav class="container">
        <ul>
            <li id="nav1" onclick="navSection(1)">代理</li>
            <li id="nav2" onclick="navSection(2)">直连</li>
            <li id="nav3" onclick="navSection(3)">更新</li>
            <li id="nav4" onclick="navSection(4)">设置</li>
            <li id="nav5" onclick="navSection(5)">命令</li>
        </ul>
    </nav>
    <section class="container">
        <div id="section1">
            <aside>
                <ul id="proxy1" class="placeholder-input">
                    <span>代理设置：</span>
                    <li>
                        <label>地址：</label>
                        <input type="text" name="address" list="address" class="text" id="address1">
                        <!--<span>例如：127.0.0.1、8.8.8.9</span>-->
                    </li>
                    <li>
                        <label>端口：</label>
                        <input type="text" name="port" list="port" class="text" id="port1">
                        <!--<span>例如：8118、1083、8580</span>-->
                    </li>
                    <li>
                        <button type="submit" class="submit" id="submit1">保存</button>
                    </li>
                </ul>
            </aside>
            <button type="button" class="button" id="download-v2rayN" onclick="shell('下载\\下载v2rayN.bat')">下载V2rayN</button>
            <button type="button" class="button" id="download-xray" onclick="shell('下载\\下载xray内核.bat')">下载Xray</button>
            <button type="button" class="button" id="download-v2ray" onclick="shell('下载\\下载v2ray内核.bat')">下载V2ray</button>
            <button type="button" class="button" id="download-naive" onclick="shell('下载\\下载naive.bat')">下载Naive</button>
            <button type="button" class="button" id="download-gost" onclick="shell('下载\\下载gost.bat')">下载Gost</button>
            <button type="button" class="button" id="download-hysteria" onclick="shell('下载\\下载hysteria.bat')">下载Hysteria</button>
            <button type="button" class="button" id="download-mihomo" onclick="shell('下载\\下载mihomo.bat')">下载Mihomo</button>
            <button type="button" class="button" id="download-geph" onclick="shell('下载\\下载迷雾通.bat')">下载迷雾通</button>
            <button type="button" class="button" id="download-psiphon" onclick="shell('下载\\下载赛风.bat')">下载赛风</button>
            <button type="button" class="button" id="download-freegate" onclick="shell('下载\\下载自由门.bat')">下载自由门</button>
            <button type="button" class="button" id="download-wj" onclick="shell('下载\\下载无界.bat')">下载无界</button>
            <button type="button" class="button" id="download-tor-browse" onclick="shell('下载\\下载Tor浏览器.bat')">下载Tor浏览器</button>
            <button type="button" class="button" id="download-firefox-browse" onclick="shell('下载\\下载火狐浏览器.bat')">下载火狐浏览器</button>
            <button type="button" class="button" id="download-firefox-addons" onclick="shell('下载\\下载火狐扩展.bat')">下载火狐扩展</button>
            <button type="button" class="button" id="download-tor" onclick="shell('下载\\下载tor内核.bat')">下载Tor内核</button>
            <button type="button" class="button" id="download-sing-box" onclick="shell('下载\\下载sing-box.bat')">下载Sing-box</button>
            <button type="button" class="button" id="download-throne" onclick="launchThroneDownload()">下载Throne</button>
            <button type="button" class="button" id="download-vpngate" onclick="shell('下载\\下载vpngate.bat')">下载VPNgate</button>
            <button type="button" class="button" id="download-ssh" onclick="shell('下载\\下载ssh.bat')">下载Ssh</button>
            <button type="button" class="button" id="download-veracrypt" onclick="shell('下载\\下载VeraCrypt.bat')">下载VeraCrypt</button>
            <button type="button" class="button" id="download-vmware" onclick="shell('下载\\下载VMware.bat')">下载VMware</button>
            <button type="button" class="button" id="download-fdm" onclick="shell('下载\\下载fdm.bat')">下载FDM</button>
        </div>
        <div id="section2">
            <aside>
                <div>
                    <span>网络代理：</span>
                    <span>不使用代理</span>
                    <label class="switch">
                        <input type="checkbox" id="proxy-toggle">
                        <span class="slider"></span>
                    </label>
                    <span>使用代理</span>
                </div>
                <ul id="proxy2" class="placeholder-input">
                    <span>代理设置：</span>
                    <li>
                        <label>地址：</label>
                        <input type="text" name="address" list="address" class="text" id="address2">
                        <!--<span>例如：127.0.0.1、8.8.8.9</span>-->
                    </li>
                    <li>
                        <label>端口：</label>
                        <input type="text" name="port" list="port" class="text" id="port2">
                        <!--<span>例如：8118、1083、8580</span>-->
                    </li>
                    <li>
                        <button type="submit" class="submit" id="submit2">保存</button>
                    </li>
                </ul>
            </aside>
            <button type="button" class="button" id="download-win11-23h2" onclick="shell('下载\\下载win11-23H2.bat')">Win11-23H2补丁</button>
            <button type="button" class="button" id="download-win11-24h2" onclick="shell('下载\\下载win11-24H2.bat')">Win11-24H2补丁</button>
            <button type="button" class="button" id="download-win11-25h2" onclick="shell('下载\\下载win11-25H2.bat')">Win11-25H2补丁</button>
            <button type="button" class="button" id="download-win10-21h2-x64" onclick="shell('下载\\下载win10-21H2-64.bat')">Win10-21H2补丁x64</button>
            <button type="button" class="button" id="download-win10-21h2-x32" onclick="shell('下载\\下载win10-21H2-32.bat')">Win10-21H2补丁x32</button>
            <button type="button" class="button" id="download-win10-1809-x64" onclick="shell('下载\\下载win10-1809-64.bat')">Win10-1809补丁x64</button>
            <button type="button" class="button" id="download-win10-1809-x32" onclick="shell('下载\\下载win10-1809-32.bat')">Win10-1809补丁x32</button>
            <button type="button" class="button" id="download-win10-1607-x64" onclick="shell('下载\\下载win10-1607-64.bat')">Win10-1607补丁x64</button>
            <button type="button" class="button" id="download-win10-1607-x32" onclick="shell('下载\\下载win10-1607-32.bat')">Win10-1607补丁x32</button>
            <button type="button" class="button" id="download-mpam" onclick="shell('下载\\下载微软病毒库.bat')">下载微软病毒库</button>
            <button type="button" class="button" id="download-7z" onclick="shell('下载\\下载7z.bat')">下载7z</button>
            <button type="button" class="button" id="download-vbox" onclick="shell('下载\\下载vbox.bat')">下载Vbox</button>
            <button type="button" class="button" id="download-vbox-7.0x" onclick="shell('下载\\下载vbox7.0x.bat')">下载Vbox-7.0x</button>
            <button type="button" class="button" id="download-idm" onclick="shell('下载\\下载idm.bat')">下载IDM</button>
        </div>
        <div id="section3">
            <button type="button" class="button" id="update-all-soft" onclick="shell('更新\\软件自动更新.bat')">一键更新所有软件</button>
            <button type="button" class="button" id="update-system-patch" onclick="shell('更新\\补丁安装程序.bat')">更新系统补丁</button>
            <button type="button" class="button" id="update-mpam" onclick="shell('更新\\更新病毒库.bat')">更新病毒库</button>
            <button type="button" class="button" id="update-xray" onclick="shell('更新\\更新xray内核.bat')">更新Xray内核</button>
            <button type="button" class="button" id="update-v2ray" onclick="shell('更新\\更新v2ray内核.bat')">更新V2ray内核</button>
            <button type="button" class="button" id="update-naive" onclick="shell('更新\\更新naive.bat')">更新Naive</button>
            <button type="button" class="button" id="update-tor" onclick="shell('更新\\更新tor内核.bat')">更新Tor内核</button>
            <button type="button" class="button" id="update-firefox" onclick="shell('更新\\Windows_火狐安装设置脚本.bat')">更新火狐</button>
            <button type="button" class="button" id="update-tor-browser" onclick="shell('更新\\Windows_Tor安装设置脚本.bat')">更新Tor浏览器</button>
            <button type="button" class="button" id="simproxy" onclick="shell('更新\\更新simproxy.bat')">更新simproxy</button>
            <button type="button" class="button" id="update-v2rayN" onclick="shell('更新\\更新v2rayN.bat')">更新V2rayN</button>
            <button type="button" class="button" id="update-gost" onclick="shell('更新\\更新gost.bat')">更新Gost</button>
            <button type="button" class="button" id="update-sing-box" onclick="shell('更新\\更新sing-box.bat')">更新Sing-box</button>
            <button type="button" class="button" id="update-throne" onclick="shell('更新\\更新Throne.bat')">更新Throne</button>
            <button type="button" class="button" id="update-hysteria" onclick="shell('更新\\更新hysteria.bat')">更新Hysteria</button>
            <button type="button" class="button" id="update-mihomo" onclick="shell('更新\\更新mihomo.bat')">更新Mihomo</button>
            <button type="button" class="button" id="update-geph" onclick="shell('更新\\更新迷雾通.bat')">更新迷雾通</button>
            <button type="button" class="button" id="update-psiphon" onclick="shell('更新\\更新赛风.bat')">更新赛风</button>
            <button type="button" class="button" id="update-freegate" onclick="shell('更新\\更新自由门.bat')">更新自由门</button>
            <button type="button" class="button" id="update-wj" onclick="shell('更新\\更新无界.bat')">更新无界</button>
            <button type="button" class="button" id="update-7z" onclick="shell('更新\\更新7z.bat')">更新7z</button>
            <button type="button" class="button" id="update-idm" onclick="shell('更新\\更新IDM.bat')">更新IDM</button>
            <button type="button" class="button" id="update-fdm" onclick="shell('更新\\更新FDM.bat')">更新FDM</button>
            <button type="button" class="button" id="update-vbox" onclick="shell('更新\\更新Vbox.bat')">更新Vbox</button>
            <button type="button" class="button" id="update-vmware" onclick="shell('更新\\更新VMware.bat')">更新VMware</button>
            <button type="button" class="button" id="update-vpngate" onclick="shell('更新\\更新vpngate.bat')">更新VPNgate</button>
            <button type="button" class="button" id="update-ssh" onclick="shell('更新\\更新ssh.bat')">更新Ssh</button>
        </div>
        <div id="section4">
            <button type="button" class="button" id="move4" onclick="shell('设置\\系统改身份.bat')">一键修改搬家4项</button>
            <button type="button" class="button" id="change-sid" onclick="shell('设置\\更改SID.bat')">更改SID</button>
            <button type="button" class="button" id="change-mac-and-computer-name" onclick="shell('设置\\更改MAC和计算机名.bat')">更改MAC和计算机名</button>
            <button type="button" class="button" id="change-computer-name" onclick="shell('设置\\更改计算机名.bat')">更改计算机名</button>
            <button type="button" class="button" id="change-mac" onclick="shell('设置\\网卡管理工具.hta')">更改网卡MAC</button>
            <button type="button" class="button" id="clean-system" onclick="shell('设置\\清理系统垃圾.bat')">清理系统垃圾</button>
            <button type="button" class="button" id="cloudflareST-ip" onclick="shell('设置\\CloudflareST一键优选IP.bat')">优选IP</button>
            <button type="button" class="button" id="file-move-vbox" onclick="shell('设置\\文件快捷移动vbox.bat')">文件移动（Vbox）</button>
            <button type="button" class="button" id="file-move-vm" onclick="shell('设置\\文件快捷移动VM.bat')">文件移动（VM）</button>
            <button type="button" class="button" id="clean-virtual-diskspace-v" onclick="shell('设置\\清理虚拟机磁盘空间-虚拟机.bat')">清理虚拟机磁盘空间-虚拟机</button>
            <button type="button" class="button" id="clear-idm-time" onclick="shell('设置\\消除idm的时间限制批处理.bat')">消除idm时间限制 </button>
            <button type="button" class="button" id="change-datetime" onclick="shell('设置\\更改时间和日期.bat')">更改日期和时间</button>
            <button type="button" class="button" id="deep-freeze-service" onclick="shell('设置\\冰点图标管理.bat')">冰点图标管理</button>
            <button type="button" class="button" id="clean-virtual-diskspace-z" onclick="shell('设置\\清理虚拟机磁盘空间-主机.bat')">清理虚拟机磁盘空间-主机</button>
            <button type="button" class="button" id="calculate-crypt" onclick="calculateCrypt()">校验文件</button>
        </div>
        <div id="section5">
            <button type="button" class="button" onclick="commandElevated('secpol.msc')">本地安全策略</button>
            <button type="button" class="button" onclick="commandElevated('WF.msc')">Windows防火墙</button>
            <button type="button" class="button" onclick="commandElevated('regedit.exe')">注册表编辑器</button>
            <button type="button" class="button" onclick="commandElevated('gpedit.msc')">本地组策略</button>
            <button type="button" class="button" onclick="commandElevated('compmgmt.msc')">计算机管理</button>
            <button type="button" class="button" onclick="commandElevated('certlm.msc')">证书管理</button>
            <button type="button" class="button" onclick="commandElevated('netplwiz.exe')">用户账户</button>
            <button type="button" class="button" onclick="command('appwiz.cpl')">程序和功能</button>
            <button type="button" class="button" onclick="commandElevated('services.msc')">服务</button>
            <button type="button" class="button" onclick="command('ncpa.cpl')">网络连接</button>
            <button type="button" class="button" onclick="command('SnippingTool.exe')">截图</button>
            <button type="button" class="button" onclick="command('control')">控制面板</button>
            <button type="button" class="button" onclick="command('wscui.cpl')">安全和维护</button>
            <button type="button" class="button" onclick="command('powercfg.cpl')">电源选项</button>
            <button type="button" class="button" onclick="command('timedate.cpl')">日期和时间</button>
            <button type="button" class="button" onclick="command('mmsys.cpl')">系统声音</button>
            <button type="button" class="button" onclick="command('main.cpl')">鼠标属性</button>
            <button type="button" class="button" onclick="command('msinfo32')">系统信息</button>
            <button type="button" class="button" onclick="command('taskmgr')">任务管理器</button>
            <button type="button" class="button" onclick="command('perfmon.exe')">资源监视器</button>
            <button type="button" class="button" onclick="command('cleanmgr')">磁盘清理</button>
            <button type="button" class="button" onclick="command('cmd.exe')">CMD命令</button>
            <button type="button" class="button" onclick="command('mspaint.exe')">画图</button>
            <button type="button" class="button" onclick="command('calc.exe')">计算器</button>
            <button type="button" class="button" onclick="command('desk.cpl')">屏幕分辨率</button>
        </div>
    </section>
    <script language="JavaScript">
        //配置窗口大小
        //获取屏幕分辨率后自动调整窗口大小，比例为屏幕的一半
        //alert("窗口边界的水平尺寸：" + outerWidth + "\n窗口边界的垂直尺寸：" + outerHeight + "\n窗口内容区的水平尺寸：" + innerWidth + "\n窗口内容区的垂直尺寸：" + innerHeight + "\n屏幕宽度" + screen.width + "\n屏幕高度" + screen.height);
        var config, configFile, width, height, os, theme, size, proxy, address1, port1, address2, mh, port2;
        // 防火墙生命周期只跟随启动时读取的虚拟机模式，不依赖保存时会变化的 os。
        var isVirtualMachineMode = false;
        //var screen.width * 2 / 5;
        //var screen.height / 2;
        var offsetX = 0;
        var offsetY = 0;
        var fso = new ActiveXObject("Scripting.FileSystemObject");
        var cmd = new ActiveXObject("WScript.Shell");
        //获取当前文件路径
        var currentlocation = window.location.pathname;
        //使用\分割文件夹，第一个\转义后面的\
        var escaped = currentlocation.split("\\");
        //获取当前文件夹路径
        var directoryPath = currentlocation.replace(escaped[escaped.length - 1], "");
        //检测配置文件
        config = fso.FileExists(directoryPath + '/config.ini');

        while (config !== true) {
            var result = prompt("Windows工具箱需要设置系统类型，请选择序号：\n1、主机；2、虚拟机（包括主机翻墙、A机、B机、单B机）");
            //设置窗口默认值大小
            width = 830;
            height = 670;

            if (result == 1) {
                configFile = fso.CreateTextFile(directoryPath + '/config.ini', true, false);
                configFile.WriteLine("width=" + width);
                configFile.WriteLine("height=" + height);
                configFile.WriteLine("os=主机");
                configFile.WriteLine("theme=true");
                configFile.WriteLine("size=");
                configFile.WriteLine("address1=127.0.0.1");
                configFile.WriteLine("port1=1081");
                configFile.WriteLine("proxy=");
                configFile.WriteLine("address2=");
                configFile.WriteLine("port2=");
                configFile.Close();
                break;
            } else if (result == 2) {
                configFile = fso.CreateTextFile(directoryPath + '/config.ini', true, false);
                configFile.WriteLine("width=" + width);
                configFile.WriteLine("height=" + height);
                configFile.WriteLine("os=虚拟机");
                configFile.WriteLine("theme=true");
                configFile.WriteLine("size=");
                configFile.WriteLine("address1=127.0.0.1");
                configFile.WriteLine("port1=1081");
                configFile.WriteLine("proxy=");
                configFile.WriteLine("address2=");
                configFile.WriteLine("port2=");
                configFile.Close();
                break;
            } else if (result !=1 || result !=2 || result == "undefined") {
                alert("输入不正确，请重新输入序号！");
            } else {
                close();
            }
        }

        window.onload = function() {
            //获取标题
            var title = document.getElementById('hta').applicationName;
            //获取版本
            var version = document.getElementById('hta').version;
            document.getElementById('title').innerHTML = title + " " + version;
            document.getElementById('version').innerHTML = "版本：" + version;
            
            //获取配置文件
            var configFile = fso.OpenTextFile(directoryPath + '/config.ini', 1);
            var content = configFile.ReadAll();
            configFile.Close();
            var config = {};
            var lines = content.split(/\r?\n/);
            for (var i = 0; i < lines.length; i++) {
              var line = lines[i];
              if (line.trim() !== "") {
                var separator = line.indexOf("=");
                if (separator < 0) {
                    continue;
                }
                var key = line.substring(0, separator).trim();
                var value = line.substring(separator + 1).trim();
                config[key] = value;
                }
            }

            isVirtualMachineMode = (config.os === "虚拟机");

            //在启动时请求窗口大小和窗口居中
            //alert("窗口边界的水平尺寸：" + outerWidth + "\n窗口边界的垂直尺寸：" + outerHeight + "\n窗口内容区的水平尺寸：" + innerWidth + "\n窗口内容区的垂直尺寸：" + innerHeight + "\n屏幕宽度" + screen.width + "\n屏幕高度" + screen.height + "\n宽度" + width + "\n高度" + height);
            window.resizeTo(config.width, config.height);
            window.moveTo(((screen.width - config.width) / 2) - offsetX, ((screen.height - config.height) / 2) - offsetY);

            var calculateCrypt = document.getElementById("calculate-crypt");
            //calculateCrypt.onclick = function() {
            //    alert('<input type="file" id="fileInput" onchange="calculate(this.files[0])"><div>MD5值：<span id="md5Value"></span></div><div>SHA1值：<span id="sha1Value"></span></div><div>SHA256值：<span id="sha256Value"></span></div><div>SHA512值：<span id="sha512Value"></span></div>')
            //}

            //根据系统类型设置项目显示与隐藏
            //true不能添加引号，否则失效
            if (config.os === "主机") {
                document.getElementById("os").innerHTML = config.os;
                document.getElementById('nav1').style.display = "none";
                document.getElementById('section1').style.display = "none";
                document.getElementById('nav2').style.display = "none";
                document.getElementById('section2').style.display = "none";
                document.getElementById('update-idm').style.display = "none";
                document.getElementById('update-fdm').style.display = "none";
                document.getElementById('update-tor-browser').style.display = "none";
                document.getElementById('update-tor').style.display = "none";
                document.getElementById('update-firefox').style.display = "none";
                document.getElementById('simproxy').style.display = "none";
                document.getElementById('update-v2rayN').style.display = "none";
                document.getElementById('update-xray').style.display = "none";
                document.getElementById('update-v2ray').style.display = "none";
                document.getElementById('update-naive').style.display = "none";
                document.getElementById('update-gost').style.display = "none";
                document.getElementById('update-geph').style.display = "none";
                document.getElementById('update-psiphon').style.display = "none";
                document.getElementById('update-freegate').style.display = "none";
                document.getElementById('update-wj').style.display = "none";
                document.getElementById('update-vpngate').style.display = "none";
                document.getElementById('update-ssh').style.display = "none";
                document.getElementById('update-sing-box').style.display = "none";
                document.getElementById('update-throne').style.display = "none";
                document.getElementById('update-hysteria').style.display = "none";
                document.getElementById('update-mihomo').style.display = "none";
                document.getElementById('move4').style.display = "none";
                document.getElementById('cloudflareST-ip').style.display = "none";
                document.getElementById('file-move-vbox').style.display = "none";
                document.getElementById('file-move-vm').style.display = "none";
                document.getElementById('clean-virtual-diskspace-v').style.display = "none";
                document.getElementById('clear-idm-time').style.display = "none";
                navSection(3);
            }
            if (config.os === "虚拟机") {
                document.getElementById("os").innerHTML = config.os;
                document.getElementById('update-vbox').style.display = "none";
                document.getElementById('update-vmware').style.display = "none";
                document.getElementById('update-vpngate').style.display = "none";
                document.getElementById('update-ssh').style.display = "none";
                document.getElementById('change-mac-and-computer-name').style.display = "none";
                document.getElementById('change-datetime').style.display = "none";
                document.getElementById('deep-freeze-service').style.display = "none";
                document.getElementById('clean-virtual-diskspace-z').style.display = "none";
                navSection(1);
            }
            if (config.theme == "true") {
                changeTheme('dark');
            } else {
                changeTheme('light');
            }
            if (config.size == "true") {
                changeSize('large');
            } else {
                changeSize('small');
            }
            
            document.getElementById('address1').value = config.address1 || '127.0.0.1';
            document.getElementById('port1').value = config.port1 || '1081';
            document.getElementById('address2').value = config.address2 || "";
            document.getElementById('port2').value = config.port2 || "";
            
            if (config.proxy == "true") {
                changeProxy('proxy');
            } else {
                changeProxy('direct');
            }
            
            // 设置事件监听器
            if (isVirtualMachineMode) {
                ensureDirectDownloadFirewall();
            }
            setupEventListeners();
            
        }

        // 创建或修复桌面快捷方式。普通运行写当前用户桌面；管理员运行写公共桌面，
        // 避免使用另一管理员账户提权后把快捷方式留在管理员自己的桌面。
        function normalizeWindowsPath(path) {
            return String(path || "").replace(/\//g, "\\").replace(/\\+$/, "").toLowerCase();
        }

        function shortcutMatches(shortcutPath, targetPath, workingDirectory) {
            if (!fso.FileExists(shortcutPath)) return false;
            try {
                var existing = cmd.CreateShortcut(shortcutPath);
                return normalizeWindowsPath(existing.TargetPath) === normalizeWindowsPath(targetPath) &&
                    normalizeWindowsPath(existing.WorkingDirectory) === normalizeWindowsPath(workingDirectory) &&
                    String(existing.Arguments || "") === "";
            } catch (error) {
                return false;
            }
        }

        function ensureDesktopShortcut() {
            var launcherPath = decodeURIComponent(window.location.href).replace(/^file:\/\/\//i, "").replace(/\//g, "\\");
            if (/^\\[A-Za-z]:/.test(launcherPath)) launcherPath = launcherPath.substring(1);
            var toolDirectory = fso.GetParentFolderName(launcherPath);
            var targetPath = fso.BuildPath(toolDirectory, "Windows工具箱.vbs");
            if (!fso.FileExists(targetPath)) {
                alert("无法创建桌面快捷方式，启动文件不存在：\n" + targetPath + "\n请重新解压完整的工具箱文件。");
                return;
            }

            var comSpec = cmd.ExpandEnvironmentStrings("%ComSpec%");
            var fltmcPath = fso.BuildPath(fso.GetParentFolderName(comSpec), "fltmc.exe");
            var elevationCheck = String.fromCharCode(34) + comSpec + String.fromCharCode(34) + " /d /c " +
                String.fromCharCode(34) + fltmcPath + String.fromCharCode(34) + " >nul 2>nul";
            var elevated = cmd.Run(elevationCheck, 0, true) === 0;
            var userDesktop = cmd.SpecialFolders("Desktop");
            var publicDesktop = "";
            try { publicDesktop = cmd.SpecialFolders("AllUsersDesktop"); } catch (error) { }
            if (!publicDesktop) publicDesktop = cmd.ExpandEnvironmentStrings("%PUBLIC%\\Desktop");

            var desktopPath = elevated ? publicDesktop : userDesktop;
            var shortcutPath = fso.BuildPath(desktopPath, "Windows工具箱.lnk");
            var publicShortcutPath = fso.BuildPath(publicDesktop, "Windows工具箱.lnk");

            // 公共桌面已有正确快捷方式时，删除个人桌面的同名副本，避免用户看到两个入口。
            if (!elevated && shortcutMatches(publicShortcutPath, targetPath, toolDirectory)) {
                try {
                    if (fso.FileExists(shortcutPath)) fso.DeleteFile(shortcutPath, true);
                } catch (error) {
                    var duplicateReason = error.description || error.message || String(error);
                    alert("公共桌面快捷方式已经可用，但无法删除个人桌面的重复快捷方式：\n" + shortcutPath + "\n原因：" + duplicateReason);
                }
                return;
            }
            if (shortcutMatches(shortcutPath, targetPath, toolDirectory)) return;

            try {
                if (!fso.FolderExists(desktopPath)) throw new Error("桌面目录不存在：" + desktopPath);
                var shortcut = cmd.CreateShortcut(shortcutPath);
                shortcut.TargetPath = targetPath;
                shortcut.Arguments = "";
                shortcut.IconLocation = cmd.ExpandEnvironmentStrings("%SystemRoot%\\System32\\WSCollect.exe");
                shortcut.WorkingDirectory = toolDirectory;
                shortcut.Description = "Windows工具箱";
                shortcut.Save();
                if (!shortcutMatches(shortcutPath, targetPath, toolDirectory)) throw new Error("保存后校验失败");
            } catch (error) {
                var reason = error.description || error.message || String(error);
                alert("创建桌面快捷方式失败。\n目标位置：" + shortcutPath + "\n原因：" + reason + "\n建议以普通方式启动一次；如果仍失败，请检查桌面目录权限。");
            }
        }

        ensureDesktopShortcut();

        //检测是否安装7z
        var z7 = fso.FileExists("C:/Program Files/7-Zip/7z.exe");
        if (z7 !== true) {
            alert("没有检测到 7z 软件，请安装 7z 软件，否则有些功能无法使用！");
        }

        //TODO添加校验所有文件

        //在注册表添加sdelete和sigcheck软件的许可证，注册表使用反斜杠分割项目
        var sdelete = cmd.RegWrite("HKCU\\SOFTWARE\\Sysinternals\\SDelete\\EulaAccepted", "1", "REG_DWORD");
        //var sigcheck = cmd.RegWrite("HKCU\\SOFTWARE\\Sysinternals\\sigcheck\\EulaAccepted", "1", "REG_DWORD");
        //var systemInfo = cmd.RegRead("HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment\\PROCESSOR_ARCHITECTURE");
        //if (systemInfo === "x86") {
        //    var sdelete = directoryPath+'\Script\\设置\\sdelete.exe /accepteula';
        //    var sigcheck=directoryPath+'\Script\\公共使用\\sigcheck.exe /accepteula';
        //} else if (systemInfo === "AMD64") {
        //    var sdelete = directoryPath+'\Script\\设置\\sdelete64.exe /accepteula';
        //    var sigcheck=directoryPath+'\Script\\公共使用\\sigcheck64.exe /accepteula';
        //} else {
        //    alert("无法确定Windows系统位数");
        //    close();
        //}
        //cmd.CurrentDirectory = directoryPath;
        //cmd.run("cmd.exe /c start /wait /min " + sdelete);
        //cmd.run("cmd.exe /c start /wait /min " + sigcheck);

        // 设置事件监听器
        function setupEventListeners() {
            var themeToggle = document.getElementById('theme-toggle');
            var sizeToggle = document.getElementById('size-toggle');
            var proxyToggle = document.getElementById('proxy-toggle');
            var submit1 = document.getElementById("submit1");
            var submit2 = document.getElementById("submit2");
            if (themeToggle.addEventListener) {
                themeToggle.addEventListener('change', function() {
                    if (this.checked) {
                        changeTheme('dark');
                        collectConfig();
                        saveConfig();
                    } else {
                        changeTheme('light');
                        collectConfig();
                        saveConfig();
                    }
                }, false);
            }
            if (sizeToggle.addEventListener) {
                sizeToggle.addEventListener('change', function() {
                    if (this.checked) {
                        changeSize('large');
                        collectConfig();
                        width = 950;
                        height = 630;
                        saveConfig();
                        showConfirm();
                    } else {
                        changeSize('small');
                        collectConfig();
                        width = 830;
                        height = 590;
                        saveConfig();
                        showConfirm();
                    }
                }, false);
            }
            if (proxyToggle.addEventListener) {
                proxyToggle.addEventListener('change', function() {
                    if (this.checked) {
                        changeProxy('proxy');
                        collectConfig();
                        saveConfig();
                    } else {
                        changeProxy('direct');
                        collectConfig();
                        saveConfig();
                    }
                }, false);
            }
            if (submit1.addEventListener) {
                submit1.addEventListener('click', function() {
                    var addressCheck1 = document.getElementById("address1").value;
                    if (isValidIPAddress(addressCheck1)) {
                        document.getElementById("address1").style.borderColor = '#090';
                    } else {
                        alert('请输入有效的IP地址');
                        document.getElementById("address1").style.borderColor = '#F00';
                        address1 = '';
                        return false;
                    }
                    var portCheck1 = document.getElementById("port1").value;
                    if (isValidPort(portCheck1)) {
                        document.getElementById("port1").style.borderColor = '#090';
                    } else {
                        alert('请输入有效的端口号');
                        document.getElementById("port1").style.borderColor = '#F00';
                        port1 = '';
                        return false;
                    }
                    collectConfig();
                    saveConfig();
                    alert('保存成功！')
                    return true;
                }, false);
            }
            if (submit2.addEventListener) {
                submit2.addEventListener('click', function() {
                    var addressCheck2 = document.getElementById("address2").value;
                    if (isValidIPAddress(addressCheck2)) {
                        document.getElementById("address2").style.borderColor = '#090';
                    } else {
                        alert('请输入有效的IP地址');
                        document.getElementById("address2").style.borderColor = '#F00';
                        address2 = '';
                        return false;
                    }
                    var portCheck2 = document.getElementById("port2").value;
                    if (isValidPort(portCheck2)) {
                        document.getElementById("port2").style.borderColor = '#090';
                    } else {
                        alert('请输入有效的端口号');
                        document.getElementById("port2").style.borderColor = '#F00';
                        port2 = '';
                        return false;
                    }
                    collectConfig();
                    saveConfig();
                    alert('保存成功！')
                    return true;
                }, false);
            }
        }

        // 应用主题
        function changeTheme(theme) {
            currentTheme = theme;
            var body = document.body;
            var themeToggle = document.getElementById('theme-toggle');

            // 移除所有主题类
            body.className = body.className.replace(/\b(light-theme|dark-theme)\b/g, '');
            
            // 添加新主题类
            body.className += ' ' + theme + '-theme';

            if (theme === 'dark') {
                themeToggle.checked = true;
            } else {
                themeToggle.checked = false;
            }

        }

        //更改字体大小
        function changeSize(size) {
            if (size === "large") {
                document.getElementById('size-toggle').checked = true;
                document.body.style.fontSize = "22px";
            } else {
                document.getElementById('size-toggle').checked = false;
                document.body.style.fontSize = "16px";
            }

        }
        
        function showConfirm() {
            var result = confirm('立即重新启动以应用最新设置？');
            if (result) {
                cmd.CurrentDirectory = directoryPath;
                var response = cmd.run('Windows工具箱.vbs');
                window.close();
                return response;
            }
        }

        //更改代理设置
        function changeProxy(proxy) {
            //获取配置文件
            var configFile = fso.OpenTextFile(directoryPath + '/config.ini', 1);
            var content = configFile.ReadAll();
            configFile.Close();
            var config = {};
            var lines = content.split(/\r?\n/);
            for (var i = 0; i < lines.length; i++) {
              var line = lines[i];
              if (line.trim() !== "") {
                var separator = line.indexOf("=");
                if (separator < 0) {
                    continue;
                }
                var key = line.substring(0, separator).trim();
                var value = line.substring(separator + 1).trim();
                config[key] = value;
              }
            }
            
            if (proxy === "proxy") {
                document.getElementById('proxy-toggle').checked = true;
                document.getElementById('proxy2').style.display = "block";
                document.getElementById('address2').value = config.address2;
                mh = ":"
                document.getElementById('port2').value = config.port2;
            } else {
                document.getElementById('proxy-toggle').checked = false;
                document.getElementById('proxy2').style.display = "none";
                mh = "";
            }

        }

        //检查IP地址是否合法
        function isValidIPAddress(addressCheck) {
            var ipAddressRegex = /^(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)$/;
            return ipAddressRegex.test(addressCheck);
        }

        //检查端口是否合法
        function isValidPort(portCheck) {
            var portRegex = /^\d{1,5}$/;
            return portRegex.test(portCheck);
        }



        //导航处，点击哪个按钮就改变哪个按钮背景颜色和显示内容
        function navSection(n) {
            for (var i = 1; i < 6; i++) {
                document.getElementById("nav" + i).style.backgroundColor = '';
                document.getElementById("section" + i).style.display = "none";
            }
            if (n == 1) {
                document.getElementById("nav" + n).style.backgroundColor = "#28a745";
            }
            if (n == 2) {
                document.getElementById("nav" + n).style.backgroundColor = "#007bff";
            }
            if (n == 3) {
                document.getElementById("nav" + n).style.backgroundColor = "#545b62";
            }
            if (n == 4) {
                document.getElementById("nav" + n).style.backgroundColor = "#e0a800";
            }
            if (n == 5) {
                document.getElementById("nav" + n).style.backgroundColor = "#138496";
            }
            if (n == 6) {
                document.getElementById("nav" + n).style.backgroundColor = "#c82333";
            }
            document.getElementById("section" + n).style.display = "block";
        }

        function calculateCrypt() {
            alert("正在写这个功能");
        }

        function calculate(file) {
            var reader = new FileReader();
            reader.onload = function (e) {
                var fileContent = e.target.result;
                var md5Value = CryptoJS.MD5(fileContent).toString();
                var sha1Value = CryptoJS.SHA1(fileContent).toString();
                var sha256Value = CryptoJS.SHA256(fileContent).toString();
                var sha512Value = CryptoJS.SHA512(fileContent).toString();
                document.getElementById('md5Value').innerText = md5Value;
                document.getElementById('sha1Value').innerText = sha1Value;
                document.getElementById('sha256Value').innerText = sha256Value;
                document.getElementById('sha512Value').innerText = sha512Value;
            };
            reader.readAsBinaryString(file);
        }

        //函数使用JS发送请求到批处理的方式
        // Throne uses a dedicated launcher so other menu actions keep their existing behavior.
        function launchThroneDownload() {
            var launcherPath = decodeURIComponent(window.location.href).replace(/^file:\/\/\//i, "").replace(/\//g, "\\");
            if (/^\\[A-Za-z]:/.test(launcherPath)) launcherPath = launcherPath.substring(1);
            var toolDirectory = fso.GetParentFolderName(launcherPath);
            var scriptPath = fso.BuildPath(toolDirectory, "Script\\下载\\下载Throne.bat");
            if (!fso.FileExists(scriptPath)) {
                alert("找不到 Throne 下载脚本：" + scriptPath);
                return;
            }
            cmd.run(String.fromCharCode(34) + scriptPath + String.fromCharCode(34), 1, false);
        }

        function shell(command) {
            var launcherPath = decodeURIComponent(window.location.href).replace(/^file:\/\/\//i, "").replace(/\//g, "\\");
            if (/^\\[A-Za-z]:/.test(launcherPath)) launcherPath = launcherPath.substring(1);
            var toolDirectory = fso.GetParentFolderName(launcherPath);
            var scriptPath = fso.BuildPath(toolDirectory, "Script\\" + command);
            if (!fso.FileExists(scriptPath)) {
                alert("找不到脚本：" + scriptPath);
                return 2;
            }
            return cmd.run(String.fromCharCode(34) + scriptPath + String.fromCharCode(34), 1, false);
        }


        function commandElevated(command) {
            var toolName = String(command || "").toLowerCase();
            var isSnapIn = toolName === "secpol.msc" || toolName === "wf.msc" || toolName === "gpedit.msc" ||
                toolName === "compmgmt.msc" || toolName === "certlm.msc" || toolName === "services.msc";
            var isExecutable = toolName === "regedit.exe" || toolName === "netplwiz.exe";
            if (!isSnapIn && !isExecutable) {
                alert("不允许以管理员权限启动未登记的系统工具：" + command);
                return 2;
            }

            var windowsDirectory = cmd.ExpandEnvironmentStrings("%SystemRoot%");
            var systemDirectory = fso.BuildPath(windowsDirectory, "System32");
            var toolPath = toolName === "regedit.exe" ? fso.BuildPath(windowsDirectory, toolName) : fso.BuildPath(systemDirectory, toolName);
            var executablePath = isSnapIn ? fso.BuildPath(systemDirectory, "mmc.exe") : toolPath;
            var arguments = isSnapIn ? String.fromCharCode(34) + toolPath + String.fromCharCode(34) : "";
            if (!fso.FileExists(executablePath) || !fso.FileExists(toolPath)) {
                alert("找不到系统管理工具：" + toolPath + "\n当前 Windows 版本可能不包含该管理工具。");
                return 2;
            }

            try {
                var shellApplication = new ActiveXObject("Shell.Application");
                shellApplication.ShellExecute(executablePath, arguments, systemDirectory, "runas", 1);
                return 0;
            } catch (error) {
                var reason = error.description || error.message || String(error);
                alert("未能以管理员权限打开系统管理工具。\n工具：" + toolPath + "\n原因：" + reason + "\n请确认 UAC 提示并使用管理员账户授权。");
                return 1;
            }
        }

        function command(command) {
            var response = cmd.run("cmd.exe /c start " + command, 0, true);
            return response;
        }

        // 收集所有配置
        function ensureDirectDownloadFirewall() {
            var firewallScript = directoryPath + "/Script/" + "下载" + "/bin/ensure_direct_download_firewall.bat";
            if (!fso.FileExists(firewallScript)) { return; }
            try {
                // 后台先检查；只有缺规则时由脚本请求提权，关闭窗口不删除规则。
                var ensureCommand = "\"" + cmd.ExpandEnvironmentStrings("%ComSpec%") + "\" /d /s /c call \"" + firewallScript + "\"";
                cmd.Run(ensureCommand, 0, false);
            } catch (error) {}
        }

        function collectConfig() {
            width = window.outerWidth;
            height =window.outerHeight;
            os = document.getElementById("os").textContent;
            theme = document.getElementById("theme-toggle").checked;
            size = document.getElementById("size-toggle").checked;
            address1 = document.getElementById("address1").value;
            port1 = document.getElementById("port1").value;
            proxy = document.getElementById("proxy-toggle").checked;
            address2 = document.getElementById("address2").value;
            port2 = document.getElementById("port2").value;
        }

        function saveConfig() {
            configFile = fso.CreateTextFile(directoryPath + '/config.ini', true, false);
            configFile.WriteLine("width=" + width);
            configFile.WriteLine("height=" + height);
            configFile.WriteLine("os=" + os);
            configFile.WriteLine("theme=" + theme);
            configFile.WriteLine("size=" + size);
            configFile.WriteLine("address1=" + address1);
            configFile.WriteLine("port1=" + port1);
            configFile.WriteLine("proxy=" + proxy);
            configFile.WriteLine("address2=" + address2);
            configFile.WriteLine("port2=" + port2);
            configFile.Close();

            if (os === "虚拟机") {
                proxyConfig();
            }
        }

        function proxyConfig() {
            configFile = fso.CreateTextFile(directoryPath + '/Script/下载/bin/config.ini', true, false);

            configFile.WriteLine("; 在下面定义各类参数吧！");
            configFile.WriteLine("; 代理参数");
            configFile.WriteLine("http=" + address1 + ":" + port1);
            configFile.WriteLine("; 离线病毒库下载链接");
            configFile.WriteLine('urlAntiMalware32="https://go.microsoft.com/fwlink/?LinkID=121721&arch=x86"');
            configFile.WriteLine('urlAntiMalware64="https://go.microsoft.com/fwlink/?LinkID=121721&arch=x64"');
            configFile.WriteLine("; 火狐浏览器下载链接");
            configFile.WriteLine('urlFirefox32="https://download.mozilla.org/?product=firefox-esr-latest-ssl&os=win&lang=zh-TW"');
            configFile.WriteLine('urlFirefox64="https://download.mozilla.org/?product=firefox-esr-latest-ssl&os=win64&lang=zh-TW"');
            configFile.WriteLine("; 暂不支持自定义Tor浏览器下载链接");
            configFile.Close();
                
            configFile = fso.CreateTextFile(directoryPath + '/Script/下载/bin/config-NW.ini', true, false);

            configFile.WriteLine("; 以下定义“内网下载”项目内的代理参数，http默认值为空，也就是不通过代理下载，如果内网软件可以正常下载的话，请不要修改这个值。");
            configFile.WriteLine("; 如果想使用代理下载内网软件，请把下方填写为http=127.0.0.1:8118类似这样，代理参数，为减少下载流量，建议修改完代理下载好相应软件后请再把参数改回来");
            configFile.WriteLine("proxyEnabled=" + proxy);
            configFile.WriteLine("http=" + address2 + ":" + port2);
            configFile.Close();
        }
    </script> 
    <script type="text/javascript" src="Style/crypto-js.js"></script>
</body>
</html>
