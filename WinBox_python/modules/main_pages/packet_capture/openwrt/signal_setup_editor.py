"""将真实设备选项装入编辑器，并生成执行器接受的白名单请求。"""
from modules.capture_services.openwrt.wireless_setup_models import WirelessRequest, validate_request


def fill(box, options, current=None, *, preserve=False):
    """只保留设备提供的值；未知值不伪造支持。"""
    box.clear()
    values = list(options)
    if preserve:
        values.insert(0, ("沿用当前" + ("（" + str(current) + "）" if current not in (None, "") else "系统设置"), None))
    for label, value in values:
        if box.findData(value) < 0:
            box.addItem(label, value)
    if not preserve and current is not None:
        index = box.findData(current)
        if index < 0:
            box.addItem(str(current) + "（当前配置）", current)
            index = box.count() - 1
        box.setCurrentIndex(index)
    box.setEnabled(box.count() > (1 if preserve else 0))
    if box.count() == 0:
        box.addItem("设备未提供此项", None)
        box.setEnabled(False)


def configure_ap(dialog, environment):
    """高级射频设置默认保持原状，只提交用户明确选择的项。"""
    data = environment.data
    radio = next(r for r in data["radios"] if r["name"] == dialog.radio_name)
    old = next((r for r in data["rows"] if dialog.row and r["section"] == dialog.row.section), {})
    dialog._old = old
    fill(dialog.channel, ([("自动", "auto")] if data.get("features", {}).get("ap_acs") else []) + [(str(c["channel"]) + (" · DFS" if c.get("restricted") else ""), str(c["channel"]))
         for c in radio.get("channels", []) if not c.get("restricted")], radio.get("channel"), preserve=True)
    fill(dialog.bandwidth_combo, [(str(m), str(m)) for m in radio.get("htmodes", [])], radio.get("htmode"), preserve=True)
    fill(dialog.country, [(c.get("iso3166", c.get("code", "")) + " · " + c.get("country", ""), c.get("iso3166", c.get("code")))
         for c in radio.get("countries", []) if len(c.get("iso3166", c.get("code", ""))) == 2], radio.get("country"), preserve=True)
    fill(dialog.power, [(str(p["dbm"]) + " dBm · " + str(p.get("mw", "?")) + " mW", str(p["dbm"]))
         for p in radio.get("powers", [])], radio.get("txpower"), preserve=True)
    supported = [(dialog.encryption.itemText(i), dialog.encryption.itemData(i)) for i in range(dialog.encryption.count())
                 if dialog.encryption.itemData(i) not in ("sae", "sae-mixed") or data.get("features", {}).get("ap_sae")]
    if radio.get("band") == "6g":
        supported = [(label, value) for label, value in supported if value == "sae"]
    fill(dialog.encryption, supported, old.get("encryption", "sae" if radio.get("band") == "6g" else "psk2"))
    dialog.hidden.setCurrentIndex(max(0, dialog.hidden.findData(old.get("hidden", "0"))))
    dialog.isolation.setCurrentIndex(max(0, dialog.isolation.findData(old.get("isolate", "0"))))
    fill(dialog.client_limit, [(dialog.client_limit.itemText(i), dialog.client_limit.itemData(i)) for i in range(dialog.client_limit.count())], old.get("maxassoc"))
    for control, key in ((dialog.wmm, "wmm"), (dialog.management, "ieee80211w")):
        control.setCurrentIndex(max(0, control.findData(old.get(key))))
    for control, key in ((dialog.dtim, "dtim_period"), (dialog.beacon, "beacon_int")):
        control.setValue(int(old.get(key, "0")) if str(old.get(key, "0")).isdigit() else 0)
    network = old.get("network", "lan")
    if isinstance(network, list):
        network = network[0] if len(network) == 1 else None
    fill(dialog.network, [(n["name"], n["name"]) for n in data["networks"] if n.get("name") != "loopback"], network)
    def encryption_changed():
        dialog.password.setEnabled(dialog.encryption.currentData() != "none")
    dialog.encryption.currentIndexChanged.connect(encryption_changed)
    encryption_changed()
    dialog.summary.setText(dialog.summary.text() + " · 当前信道 " + str(radio.get("channel", "自动")))
    dialog.save_button.setEnabled(True)


def configure_relay(dialog, environment):
    """网络接口和安全区域读取原配置；新连接使用 DHCP 及现有 wan。"""
    data = environment.data
    old = next((r for r in data["rows"] if dialog.row and r["section"] == dialog.row.section), {})
    dialog._old = old
    network = old.get("network", "")
    if isinstance(network, list):
        network = network[0] if len(network) == 1 else ""
    info = next((n for n in data["networks"] if n["name"] == network), {})
    dialog.name_edit.setText(old.get("description") or dialog.name_edit.text())
    index = dialog.protocol.findData(info.get("proto", "dhcp"))
    dialog.protocol.setCurrentIndex(index)
    for field, key in ((dialog.address, "ipaddr"), (dialog.netmask, "netmask"), (dialog.gateway, "gateway"), (dialog.dns, "dns")):
        value = info.get(key, "")
        field.setText(" ".join(value) if isinstance(value, list) else value)
    zones = data["zones"]
    current = next((z["name"] for z in zones if network and network in (z.get("network") if isinstance(z.get("network"), list) else str(z.get("network", "")).split())), "wan")
    fill(dialog.zone, [(z["name"] + (" · 已启用地址转换" if z.get("masq") == "1" else ""), z["name"]) for z in zones], current)
    fill(dialog.metric_combo, [(dialog.metric_combo.itemText(i), dialog.metric_combo.itemData(i)) for i in range(dialog.metric_combo.count())], info.get("metric"))
    dialog._network_mode_changed()
    dialog.save_button.setEnabled(True)


def ap_request(dialog):
    """只生成当前界面中可执行的配置，不读取旧密码。"""
    opts = {}
    for key, control in (("channel", dialog.channel), ("htmode", dialog.bandwidth_combo),
        ("country", dialog.country), ("txpower", dialog.power), ("encryption", dialog.encryption),
        ("hidden", dialog.hidden), ("isolate", dialog.isolation), ("maxassoc", dialog.client_limit), ("network", dialog.network), ("wmm", dialog.wmm), ("ieee80211w", dialog.management)):
        if control.currentData() is not None:
            opts[key] = control.currentData()
    for key, control in (("dtim_period", dialog.dtim), ("beacon_int", dialog.beacon)):
        if control.value():
            opts[key] = str(control.value())
    return validate_request(WirelessRequest("ap", dialog.radio_name, dialog.name_edit.text(),
        dialog.password.edit.text() if opts.get("encryption") != "none" else "",
        section=dialog.row.section if dialog.row else "", options=opts))


def relay_request(dialog, network, token=""):
    """备注与真实上级名称分开，选择手动地址时必须填写掩码。"""
    opts = {"encryption": network.encryption, "proto": dialog.protocol.currentData(),
            "zone": dialog.zone.currentData(), "dns": dialog.dns.text().strip()}
    if network.channel:
        opts["channel"] = str(network.channel)
    if dialog.lock_bssid.currentData():
        if not network.bssid:
            raise ValueError("没有可用的上级接入点地址，请先重新扫描加入。")
        opts["bssid"] = network.bssid
    else:
        opts["bssid"] = ""
    if opts["proto"] == "static":
        opts.update(ipaddr=dialog.address.text().strip(), netmask=dialog.netmask.text().strip(), gateway=dialog.gateway.text().strip())
    if dialog.metric_combo.currentData() is not None:
        opts["metric"] = dialog.metric_combo.currentData()
    return validate_request(WirelessRequest("sta", network.radio, network.ssid, dialog.password.edit.text(),
        section=dialog.row.section if dialog.row else "", label=dialog.name_edit.text(),
        options=opts, verification=token))
