# reaver_v2609.sh — WPS 秒 PIN 脚本（XTR8488 适配版）

## 功能概述

针对开启 WPS 功能的 WiFi 网络，使用 reaver 工具进行 **WPS PIN 码爆破攻击**，
自动计算/查找目标路由器的默认 PIN 码并尝试 PIN 破解，成功后提取 WiFi 密码。

**适用设备**：OpenWrt 路由器（18.06 / 21.02 / 22.03 等多版本，含单频/双频/三频）

## 亮点

| 特性 | 说明 |
|------|------|
| **零影响设计** | 自动检测空闲射频，只用空闲 radio 创建监听接口，不影响现有 WiFi |
| **智能 PIN 码策略** | 优先从内置 `pins.txt` 字典查找品牌默认 PIN → 不存在则根据 MAC 地址算法计算 |
| **MAC 地址 PIN 计算** | 根据 BSSID 后三段 + 厂商前缀生成候选 PIN |
| **两次 PIN 策略** | 默认每个 WiFi PIN 两次（默认 PIN + 算法 PIN），可自定义次数（1-15） |
| **批量 PIN 模式** | 输入 `a` 自动遍历所有 WPS WiFi 进行 PIN 攻击 |
| **PIN 状态智能检测** | 检测多种失败标志自动终止无效 PIN 并切换下一个 |
| **指定 PIN 码** | 支持手动输入 8 位 PIN 码（格式：`序列号 空格 PIN码`，如 `1 12345678`） |
| **密码自动保存** | PIN 出的密码自动保存到 `/tmp/pin_passwd.txt` 和 `/tmp/all_passwd.txt` |
| **WPS 扫描** | airodump-ng `--wps` 模式扫描，只显示支持 WPS 1.0/2.0 的 AP |
| **清理零残留** | 退出时自动删除监听接口、终止 reaver/wash 进程、清理临时文件 |

## 使用说明

```bash
# SSH 登录路由器后执行（需 root 权限）
sh reaver_v2609.sh
```

### 操作菜单

| 输入 | 功能 |
|------|------|
| `1-N` | 选择特定 WiFi 进行 PIN |
| `s` | 重新扫描 WPS WiFi |
| `a` | 批量 PIN 所有 WPS WiFi |
| `q` | 退出脚本 |
| `t` | 查看已 PIN 出的密码 |
| `N 8位PIN` | 使用指定 PIN 码攻击（如 `1 12345678`） |
| `N 次数` | 设置该 WiFi 的 PIN 次数（如 `1 3` 表示 PIN 3 次，默认 2 次） |
| `a 次数` | 批量模式下设置每个 WiFi 的 PIN 次数 |

### PIN 码策略

1. **字典优先**：从 `pins.txt` 按 MAC 前三段查找品牌默认 PIN（覆盖 TP-LINK、D-Link、Tenda 等常见品牌）
2. **算法计算**：字典无匹配时，根据 BSSID 后三段自动生成候选 PIN
3. **FTE 特殊处理**：ESSID 为 `FTE-xxxx` 格式时额外生成一个基于 ESSID 的候选 PIN
4. **默认兜底**：首次尝试 `12345670`（WPS 默认 PIN），失败后切换算法 PIN

## 依赖

| 工具 | 用途 | 需要安装的包名 |
|------|------|----------------|
| reaver | WPS PIN 攻击 | reaver |
| airodump-ng | WPS WiFi 扫描 | aircrack-ng |
| aircrack-ng | 依赖检查 | aircrack-ng |
| iw | 创建 monitor 接口 | iw |
| uci | 读取无线配置 | uci |

## 注意事项

1. **仅用于授权测试**：WPS PIN 攻击仅可在自有网络或授权测试环境中使用
2. **WPS 支持**：目标 WiFi 必须开启 WPS 功能，且 PIN 未被锁定
3. **攻击耗时**：完整 8 位 PIN 空间约 11,000 次尝试，可能需要数小时；品牌默认 PIN 可秒破
4. **频率限制**：部分路由器 WPS 失败多次后会锁定 WPS，需等待或重启路由器
5. **仅使用空闲射频**：不会触碰在用射频，确保不影响路由器正常 WiFi 功能
6. **密码存储**：PIN 成功的密码保存在 `/tmp/pin_passwd.txt` 和 `/tmp/all_passwd.txt`，重启后丢失
