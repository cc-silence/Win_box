# OpenWrt 离线包交接记录

本任务按用户要求拆成两个按钮、两个独立包。不要合并包，也不要删除 WinBox 原有 bin/openwrt_signal 自带资源。此文件与两个 *_bundle_state.json 是后续 AI 的入口；先看状态，禁止从头收集或重算已经完成的系统。

## 已完成范围

- 官方 OpenWrt 23.05.0–23.05.6、24.10.0–24.10.8、25.12.0–25.12.6，共 23 个准确版本。
- 14 个平台系列、9 种软件包架构、每包 322 个准确版本/目标/架构组合。
- qualcommax/ipq807x 在 23.05 上实际目录为 ipq807x/generic。不要把二者算成缺失或减少覆盖。
- 不包含 21.02、ImmortalWrt、x86/generic、ramips/mt76x8、rockchip/armv8、realtek/rtl838x。
- 18 组客户型号的官方固件对应关系保存在 common_bundle_coverage.json、capture_bundle_coverage.json。部分型号在早期版本没有官方镜像，这不等于缺包；这些表记录了实际可用版本。依赖覆盖不代表无线驱动支持所有抓包功能，也不代表通过真机安装。

| 包 | 内容 | 最终 ZIP 字节 |
| --- | --- | ---: |
| 常用包 | SFTP、tmux、iw、iwinfo、网页命令、中文、信号管理 Lua 依赖 | 73347702 |
| 抓包包 | aircrack-ng、hcxdumptool、reaver、iw、ip-tiny 及所需库 | 124807447 |

文件名、SHA256、云端发布状态、下载清单地址、具体版本与平台，分别以 common_bundle_state.json、capture_bundle_state.json 为准。published-and-client-verified 才表示通过用户入口真实下载验签；prepared 或 uploaded-r2 不能当作用户下载已验证。

## 本地持久数据，务必保留

相对于 WinBox_python：

- build/common-offline-20261020：常用包 inventory.json、completed_profiles、metadata、http-cache、bundle/objects。
- build/capture-offline-20261020：独立抓包包 inventory.json、completed_profiles、bundle/objects、source-refresh.json。
- build/common-offline-20261020/capture-delta/inventory.json：最初三种抓包工具的完整候选结果，不只是大小。已经使用完毕，不要再次运行 estimate_capture_delta.py。
- dist/openwrt_common 与 dist/openwrt_capture：经校验 ZIP 和 *.report.json。
- build/*-offline-publish/<ZIP SHA256>：签名清单与发布任务；不包含私钥。
- build/offline-cloud-20261020：本次云端部署、上传与用户入口验证日志。
- build/offline-public-smoke/<类别>：实际下载、验签、所有对象校验与本地传包模拟报告。
- 状态进度使用追加式 status.jsonl 和 stdout 日志；旧 status.json 是历史快照，不作为当前状态依据。

常用包 993 个独立包文件、1399 个内容对象；抓包包 456 个独立包文件、583 个内容对象。包内按内容 SHA256 去重，catalog.json 把对象映射回正确文件名。不要按对象文件没有 .ipk/.apk 后缀就判断缺包。

## 以后新增系统，只计算新系统

使用同一个保存目录，显式传 --release，绝不删旧目录。下面 NEW_RELEASE 是用户以后明确新增的准确版本，不能原样运行：

```powershell
python -m scripts.openwrt_packages.collect_common_bundle --kind common --destination build/common-offline-20261020 --release NEW_RELEASE --deliver
python -m scripts.openwrt_packages.collect_common_bundle --kind capture --destination build/capture-offline-20261020 --release NEW_RELEASE --deliver
```

默认复用 completed_profiles 的哈希校验存档，旧组合不联网、不解析索引、不求解依赖；inventory 合并旧组合，不覆盖成只有新系统。只缺文件时 --resume-inventory 复用已保存清单补下载。--refresh-selected 仅在明确需要刷新所选系统时使用，不作为日常参数。

collect_capture_bundle.py 只用于本次初始候选转换和失败续接；以后新增版本用上面的公共收集器。当前脚本发现已有 inventory 时会直接续接，不重建旧图。

换电脑或缓存丢失时，用两个 state 文件记录的正确 ZIP 和已知 SHA256，通过公共收集器的 --seed-archive、--archive-sha256、--kind 恢复对象和完成存档，再指定新增版本。不要仅凭同名 ZIP 信任文件。已有官方型号覆盖证据与 HTTP/metadata 缓存也应一起保留。

新增后只对新包做完整文件校验，再用 audit_common_bundle --kind common 或 capture 复核覆盖并更新对应 coverage JSON。发布器会拒绝覆盖记录与 ZIP 目录哈希不一致的包。发布前保留旧归档，不覆盖同名异内容的交付文件。

## 发布与客户端

```powershell
python scripts/publish_common_bundle.py --kind common --archive dist/openwrt_common/实际文件.zip --publish
python scripts/publish_common_bundle.py --kind capture --archive dist/openwrt_capture/实际文件.zip --publish
python scripts/verify_offline_bundle.py --kind common
python scripts/verify_offline_bundle.py --kind capture
```

仅 Worker 路由代码变化才加 --deploy。两个资源发布不会切换 WinBox 程序的正式/测试更新渠道。继续使用原 Windows 凭据管理器的发布密钥，不新建或更换私钥，不打印密钥。云端对象按内容 SHA256 命名，回读校验通过后才条件切换该类资源清单。

两个按钮分别在路由器常用工具依赖、路由器抓包依赖分组。共用后台下载、验签、取消、错误和线程收尾机制；页面创建不扫描离线包。页面释放只断开订阅，任务归常驻服务，退出时取消并等待真实线程结束。

本地运行资源放在软件目录 offline_packages/openwrt_common、offline_packages/openwrt_capture。安装按官方系统名、准确版本、固件目标、软件包架构、包管理器精确匹配，优先使用下载包；常用包未命中时保留原自带信号包与原下载线路。APK 本地模拟和安装禁用网络，计划需要的准确版本必须已收齐，不强制替换现有库或安装内核模块。

## 本次遇到的已解决问题

官方 25.12.6/aarch64_cortex-a53 的 libopenssl3 3.5.9-r1 下载文件变化了 1 字节。重新读取该源的官方 packages.adb 和 sha256sums，确认只有大小和 SHA256 改变，版本、依赖和提供项不变。只更新抓包清单中受影响的 5 个组合及该源索引，不重算旧图。完整证据保存在 build/capture-offline-20261020/source-refresh.json。不要恢复最初估算清单里的旧校验值，也不要关闭校验。
