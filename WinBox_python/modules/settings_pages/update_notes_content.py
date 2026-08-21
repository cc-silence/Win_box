# 更新说明内容模块
# 提供给更新说明弹窗显示的 HTML 内容，记录每个版本的主要变更。

UPDATE_NOTES_HTML = r"""
<style>
body {
  width: 100%;
  max-width: 100%;
  margin: 0;
  padding: 0;
}
p, li, td, th {
  white-space: normal;
  word-wrap: break-word;
}
table {
  width: 100%;
  max-width: 100%;
  border-collapse: collapse;
}
td, th {
  vertical-align: top;
}
h3 {
  color: #1d3042;
  margin-top: 18px;
  margin-bottom: 6px;
}
</style>

<h2>更新说明</h2>
<p>本页面记录 WinBox 每个版本的主要功能变更。</p>
<hr>

<h3>v1.0</h3>
<p>首个正式版本，包含以下功能：</p>
<ul>
  <li>软件下载管理 — 集成 aria2 下载引擎，支持并发下载、断点续传、限速和下载任务管理。</li>
  <li>版本检测与更新 — 支持脚本自动检测软件最新版本，内置多种更新策略（仅下载、运行安装器、解压覆盖、自定义脚本等），支持更新前备份和配置保留。</li>
  <li>软件配置列表 — 支持两级文件夹分类、拖拽排序、导入/导出分享包，每个下载项可独立配置下载脚本、更新方案和版本检测方式。</li>
  <li>快捷命令 — 通过全局热键打开图标启动面板，支持系统入口、CMD/PowerShell 指令、BAT/HTA/EXE 脚本，支持右键管理员运行和备用命令。</li>
  <li>常用设置 — 可自定义常用系统设置入口，以图标网格形式快速启动。</li>
  <li>常用文件 — 支持文件和文件夹分组管理，快速打开常用资源。</li>
  <li>网络代理 — 支持 WinBox 代理、系统代理和直连三种网络通道，可保存多组代理预设。</li>
  <li>用户配置管理 — 支持全部配置和资源的导入/导出分享包，方便备份和迁移。</li>
</ul>
"""


def get_update_notes_html():
    """返回更新说明的 HTML 内容。"""
    return UPDATE_NOTES_HTML
