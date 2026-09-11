# zt_v6.sh — 抓包+破解脚本（原版，uci 方式创建监听）

## 功能概述

基于 airodump-ng + aircrack-ng 的 WiFi 握手包抓取 + Deauth 掉线攻击脚本（**原版设计**）。
通过 uci 写入 wireless 配置 + `wifi reload` 创建 monitor 模式监听接口。

**适用设备**：OpenWrt 路由器（18.06 / 21.02 / 22.03 等多版本，含单频/双频/三频）

## 功能特性

- **WiFi 扫描**：airodump-ng 扫描 30 秒，列出周围 WPA 网络（含信号/BSSID/信道/客户端）
- **手动选择目标**：显示菜单选择 WiFi 序号进行攻击
- **自动抓包模式**：`a` 键进入全自动模式，按信号强度排序依次攻击
- **Deauth 掉线攻击**：发送 disassociate 帧，迫使客户端重连
- **握手包检测**：后台自动检查是否包含 handshake
- **握手包导出**：通过 nginx/uhttpd 在 8080 端口提供下载
- **内存监控**：后台检测可用内存，低于 10MB 自动停止
- **多频段菜单**：双频/三频设备可选择抓取 2.4G 或 5G

## 使用说明

```bash
# SSH 登录路由器后执行
sh zt_v6.sh

# 菜单操作：
# 选择 WiFi 序号 → 手动抓包
# a → 自动抓包
# s → 重新扫描
# t → 列出握手包
# q → 退出
# 攻击中按任意键 → 停止
# 攻击中按 d → 清理握手包
```

### 与 aircrackNG_v2609.sh 的区别

| 特性 | zt_v6.sh | aircrackNG_v2609.sh |
|------|---------|---------------------|
| 监听接口创建 | uci 写 wireless + wifi reload | iw 直接创建 hcxmon* |
| 空闲射频保护 | ❌ 会禁用所有射频再创建 | ✅ 只用空闲射频 |
| 影响现有 WiFi | ⚠️ wifi reload 会短暂断连 | ✅ 零影响 |
| 设备通用性 | ✅ 通用 | 仅 XTR8488 |
| 国家代码 | 修改为 TW | 不修改 |

## 依赖

| 工具 | 用途 | 需要安装的包名 |
|------|------|----------------|
| airodump-ng | WiFi 扫描 & 抓包 | aircrack-ng |
| aireplay-ng | Deauth 掉线攻击 | aircrack-ng |
| aircrack-ng | 检测握手包 | aircrack-ng |
| uci | 无线配置管理 | uci |
| iwinfo | 无线信息查询 | iwinfo |
| nginx 或 uhttpd | Web 文件服务器 | nginx 或 uhttpd |

## 注意事项

1. **会断开 WiFi**：`wifi reload` 会导致现有 WiFi 短暂断连
2. **修改国家代码**：会改为 TW（台湾）
3. **旧设备通用**：适用于旧版本 OpenWrt 和多种路由器，但新设备推荐 `aircrackNG_v2609.sh`
4. **攻击次数**：脚本顶部可调整 Deauth 攻击次数（默认 20 次）
5. **握手包路径**：`/tmp/cap/` 下，重启丢失
6. **建议迁移**：XTR8488/R6220 设备推荐使用 v2609 版本
