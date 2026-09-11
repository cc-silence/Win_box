# reaver_v4.sh — WPS PIN 攻击脚本（原版，uci 方式创建监听）

## 功能概述

WPS PIN 码爆破攻击脚本（**原版设计**），使用 reaver 工具攻击开启 WPS 的 WiFi 网络。
通过 uci 写入 wireless 配置 + `wifi reload` 创建 monitor 模式监听接口。

**适用设备**：OpenWrt 路由器（18.06 / 21.02 / 22.03 等多版本，含单频/双频/三频）

## 功能特性

- **WPS WiFi 扫描**：airodump-ng `--wps` 扫描，筛选支持 WPS 的 AP
- **品牌默认 PIN 字典**：内置 `pins.txt`，覆盖 TP-LINK、D-Link、Tenda、Netgear 等常见品牌
- **MAC 地址 PIN 计算**：根据 BSSID 后三段 + 校验算法生成候选 PIN
- **FTE 特殊 PIN**：ESSID 为 `FTE-xxxx` 格式时根据 ESSID 额外计算 PIN
- **两次 PIN 策略**：默认 PIN 两次（默认 PIN + 算法 PIN），可自定义 1-15 次
- **批量 PIN 模式**：`a` 键遍历所有 WPS WiFi
- **指定 PIN 码**：支持手动输入 8 位 PIN 码
- **密码保存**：PIN 成功后自动保存到 `/tmp/pin_passwd.txt` 和 `/tmp/all_passwd.txt`
- **多频段支持**：根据频段数量（单频/双频/三频）自动菜单选择监听频段

## 使用说明

```bash
# SSH 登录路由器后执行
sh reaver_v4.sh

# 菜单操作与 reaver_v2609.sh 相同
```

### 与 reaver_v2609.sh 的区别

| 特性 | reaver_v4.sh | reaver_v2609.sh |
|------|-------------|-----------------|
| 监听接口创建 | uci 写 wireless + wifi reload | iw 直接创建 hcxmon* |
| 空闲射频保护 | ❌ 会禁用所有射频再创建 | ✅ 只用空闲射频 |
| 影响现有 WiFi | ⚠️ wifi reload 会短暂断连 | ✅ 零影响 |
| 国家代码 | 修改为 TW（解锁信道限制） | 不修改 |
| 删除 default_radio | ✅ 会删除 | ❌ 不触碰 |

## 依赖

| 工具 | 用途 | 需要安装的包名 |
|------|------|----------------|
| reaver | WPS PIN 攻击 | reaver |
| airodump-ng | WPS WiFi 扫描 | aircrack-ng |
| aircrack-ng | 依赖检查 | aircrack-ng |
| uci | 无线配置管理 | uci |
| iwinfo | 无线信息查询 | iwinfo |

## 注意事项

1. **会短暂断开 WiFi**：`wifi reload` 会导致现有 WiFi 连接短暂中断（几秒到十几秒）
2. **修改国家代码**：会将射频国家代码改为 `TW`（台湾），解锁完整 5G 信道
3. **删除 default_radio**：会删除系统默认生成的 WiFi 热点配置
4. **旧设备兼容**：适用于旧版本 OpenWrt（18.06 等），但新设备推荐使用 `reaver_v2609.sh`
5. **建议迁移**：新设备（XTR8488/R6220）建议使用 v2609 版本，零影响且更稳定
