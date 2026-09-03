OpenWrt 离线抓包依赖目录。

软件包必须由 scripts/openwrt_packages/fetch_openwrt_packages.py 从 OpenWrt 官方 HTTPS 仓库下载，
按真实设备的 release、target/subtarget 和 package architecture 分类，并由 manifest.json 记录
版本、文件大小和 SHA256。没有匹配 manifest 时禁止猜测安装。
