"""无线设置的设备端原生事务；只返回白名单，不把密码或配置正文带回电脑。"""
import json
from .command_builder import quote_argument
from .signal_commands import _LUA_BINS

BOOT = r'''
local j_ok,json=pcall(require,"luci.jsonc")
local u_ok,uci=pcall(require,"uci")
local b_ok,ubus=pcall(require,"ubus")
if not (j_ok and u_ok and b_ok) then
 io.write('{"ok":false,"code":"dependencies"}'); return
end
local req=json.parse(arg[1])
local bus=ubus.connect()
local function fail(code) error({code=code},0) end
if not bus then io.write('{"ok":false,"code":"runtime"}');return end
local function rpc(object,method,args)
 local value,err=bus:call(object,method,args or {})
 if err then fail("rpc_"..object.."_"..method.."_"..tostring(err)) end
 return value or {}
end
local function optional(object,method,args)
 local value,err=bus:call(object,method,args or {})
 return not err and type(value)=="table" and value or {}
end
local function name(v) return type(v)=="string" and v:match("^[%w_]+$") end
local function q(v) return "'"..tostring(v):gsub("'","'\\''").."'" end
local function read(command)
 local p=io.popen(command.." 2>/dev/null")
 if not p then fail("read") end
 local value=p:read("*a") or "";p:close();return value
end
local function revision()
 local result={}
 for _,config in ipairs({"wireless","network","firewall"}) do
  local path="/etc/config/"..config
  local f=read("test ! -L "..path.." && sha256sum "..path):match("^(%x+)")
  if not f or #f~=64 then fail("read") end
  result[#result+1]=f
 end
 return table.concat(result)
end
local function clean()
 local c=uci.cursor()
 for _,config in ipairs({"wireless","network","firewall"}) do
  if not c:load(config) then fail("read") end
  local changes=c:changes(config)
  if type(changes)~="table" or next(changes) then fail("pending") end
 end
 return c
end
local function fields(s,keys)
 local out={}
 for _,k in ipairs(keys) do
  if type(s[k])=="string" or type(s[k])=="table" then out[k]=s[k] end
 end
 return out
end
local function inspect()
 local c=clean();local before=revision()
 local status=rpc("network.wireless","status",{})
 local radios,rows,networks,zones,active={},{},{},{},{}
 c:foreach("network","interface",function(s)
  local out=fields(s,{"proto","ipaddr","netmask","gateway","dns","metric"})
  out.name=s[".name"];networks[#networks+1]=out
 end)
 c:foreach("firewall","zone",function(s)
  zones[#zones+1]={section=s[".name"],name=s.name,network=s.network,masq=s.masq}
 end)
 c:foreach("wireless","wifi-device",function(s)
  if not name(s[".name"]) then fail("radio") end
  local phy=optional("iwinfo","phyname",{section=s[".name"]}).phyname or ""
  local rs=status[s[".name"]] or {};local ifnames={}
  for _,iface in ipairs(rs.interfaces or {}) do
   if type(iface.ifname)=="string" and iface.ifname:match("^[%w_.:%-]+$") then
    ifnames[#ifnames+1]=iface.ifname
    local ds=optional("network.device","status",{name=iface.ifname})
    if rs.up==true and not rs.pending and ds.up==true then active[#active+1]=iface.section end
   end
  end
  local caps=""
  if type(phy)=="string" and phy:match("^phy%d+$") then caps=read("iw phy "..q(phy).." info") else phy="" end
  local device=ifnames[1] or phy
  local info=device~="" and optional("iwinfo","info",{device=device}) or {}
  local out=fields(s,{"band","hwmode","channel","htmode","country","txpower","disabled"})
  out.name=s[".name"];out.phy=phy;out.interfaces=ifnames;out.capabilities=caps:sub(1,32768)
  out.channels=optional("iwinfo","freqlist",{device=device}).results or {}
  out.powers=optional("iwinfo","txpowerlist",{device=device}).results or {}
  out.countries=optional("iwinfo","countrylist",{device=device}).results or {}
  out.htmodes=info.htmodes or {}
  radios[#radios+1]=out
 end)
 c:foreach("wireless","wifi-iface",function(s)
  local out=fields(s,{"ssid","mode","device","network","encryption","hidden","isolate","maxassoc","description","disabled","bssid","wmm","ieee80211w","dtim_period","beacon_int"})
  out.section=s[".name"];out.has_key=type(s.key)=="string" and #s.key>0
  rows[#rows+1]=out
 end)
 if before~=revision() then fail("changed") end
 return {revision=before,radios=radios,rows=rows,networks=networks,zones=zones,active=active}
end
local function session()
 local value=rpc("session","create",{timeout=300})
 local sid=value.ubus_rpc_session
 if type(sid)~="string" or not sid:match("^%x+$") or #sid~=32 then fail("session") end
 local ok,err=pcall(function()
  rpc("session","grant",{ubus_rpc_session=sid,scope="uci",objects={
   {"wireless","read"},{"wireless","write"},{"network","read"},{"network","write"},{"firewall","read"},{"firewall","write"}}})
 end)
 if not ok then optional("session","destroy",{ubus_rpc_session=sid});error(err,0) end
 return {sid=sid}
end
local function sid()
 if type(req.sid)~="string" or #req.sid~=32 or not req.sid:match("^%x+$") then fail("session") end
 return req.sid
end
local function set(config,section,values)
 if not name(section) then fail("section") end
 rpc("uci","set",{ubus_rpc_session=sid(),config=config,section=section,values=values})
end
local function add(config,kind,section,values)
 if not name(section) then fail("section") end
 rpc("uci","add",{ubus_rpc_session=sid(),config=config,type=kind,name=section,values=values})
end
local function stage()
 local c=clean()
 if revision()~=req.revision then fail("changed") end
 local v=req.values;local radio=v.radio
 if not name(radio) or c:get("wireless",radio)~="wifi-device" then fail("radio") end
 if type(req.token)~="string" or not req.token:match("^%x+$") or #req.token~=16 then fail("session") end
 local section=v.section~="" and v.section or ("wb_"..req.token)
 if not name(section) then fail("section") end
 local old=c:get_all("wireless",section)
 if v.section~="" and (not old or old.mode~=v.mode or old.device~=radio) then fail("changed") end
 if v.section=="" and old then fail("changed") end
 local opts=v.options or {}
 local network=(v.mode=="ap" and opts.network) or (old and old.network) or (v.mode=="ap" and "lan" or ("wbnet_"..req.token))
 if type(network)=="table" and #network==1 then network=network[1] end
 if v.mode=="sta" and old then
  if network=="lan" or network=="loopback" then fail("shared_network") end
  c:foreach("wireless","wifi-iface",function(s)
   if s[".name"]~=section then
    local ns=type(s.network)=="table" and s.network or {s.network}
    for _,n in ipairs(ns) do if n==network then fail("shared_network") end end
   end
  end)
 end
 if type(network)~="string" or not name(network) then fail("network") end
 local wf={ssid=v.ssid,mode=v.mode,device=radio,network=network,disabled="0"}
 if v.mode=="ap" then
  if c:get("network",network)~="interface" then fail("network") end
  wf.encryption=opts.encryption or (old and old.encryption) or "psk2"
  for _,k in ipairs({"hidden","isolate","maxassoc","wmm","ieee80211w","dtim_period","beacon_int"}) do if opts[k]~=nil then wf[k]=opts[k] end end
  local rf={}
  for _,k in ipairs({"channel","htmode","country","txpower"}) do if opts[k]~=nil then rf[k]=opts[k] end end
  if next(rf) then set("wireless",radio,rf) end
 else
  if opts.channel then set("wireless",radio,{channel=opts.channel}) end
  wf.encryption=opts.encryption or (old and old.encryption) or "psk2"
  wf.description=v.label
  if opts.bssid and opts.bssid~="" then wf.bssid=opts.bssid end
  local nf={proto=req.temporary and "none" or (opts.proto or (old and c:get("network",network,"proto")) or "dhcp")}
  if not req.temporary then
   for _,k in ipairs({"ipaddr","netmask","gateway","metric"}) do if opts[k] then nf[k]=opts[k] end end
   if opts.dns and opts.dns~="" then
    nf.dns={};for address in opts.dns:gmatch("%S+") do nf.dns[#nf.dns+1]=address end
   end
  end
  if c:get("network",network)=="interface" then set("network",network,nf)
  else add("network","interface",network,nf) end
  if not req.temporary then
   local found=false
   c:foreach("firewall","zone",function(z)
    local members=type(z.network)=="table" and z.network or {}
    if type(z.network)=="string" then for n in z.network:gmatch("%S+") do members[#members+1]=n end end
    local updated={};for _,n in ipairs(members) do if n~=network then updated[#updated+1]=n end end
    if z.name==(opts.zone or "wan") then
     found=true;updated[#updated+1]=network
    end
    if #updated~=#members or z.name==(opts.zone or "wan") then set("firewall",z[".name"],{network=updated}) end
   end)
   if not found then fail("zone") end
  end
 end
 if v.password~="" then wf.key=v.password end
 if wf.encryption~="none" and v.password=="" and not (old and type(old.key)=="string" and #old.key>0) then fail("password") end
 if old then set("wireless",section,wf) else add("wireless","wifi-iface",section,wf) end
 if v.mode=="sta" and old and opts.bssid=="" and old.bssid then
  rpc("uci","delete",{ubus_rpc_session=sid(),config="wireless",section=section,option="bssid"})
 end
 if v.mode=="sta" and not req.temporary then
  local original=c:get_all("network",network) or {}
  for _,key in ipairs({"ipaddr","netmask","gateway","dns"}) do
   local clear=(key=="dns" and opts.dns=="") or (opts.proto=="dhcp" and key~="dns")
   if clear and original[key] then rpc("uci","delete",{ubus_rpc_session=sid(),config="network",section=network,option=key}) end
  end
  if opts.dns~=nil then set("network",network,{peerdns=opts.dns=="" and "1" or "0"}) end
 end
 if wf.encryption=="none" and old and old.key then
  rpc("uci","delete",{ubus_rpc_session=sid(),config="wireless",section=section,option="key"})
 end
 -- Verification temporarily stops this radio's business; rollback restores original values.
 c:foreach("wireless","wifi-iface",function(s)
  if s.device==radio and s[".name"]~=section and (req.temporary or (v.mode=="sta" and s.mode=="sta")) then
   set("wireless",s[".name"],{disabled="1"})
  end
 end)
 set("wireless",radio,{disabled="0"})
 if revision()~=req.revision then fail("changed") end
 rpc("uci","apply",{ubus_rpc_session=sid(),rollback=true,timeout=90})
 return {section=section,network=network}
end
local function status()
 local rs=rpc("network.wireless","status",{})[req.radio] or {}
 local iface=nil
 for _,v in ipairs(rs.interfaces or {}) do if v.section==req.section then iface=v.ifname end end
 if type(iface)~="string" or not iface:match("^[%w_.:%-]+$") or rs.pending or rs.up~=true then return {ready=false} end
 if req.mode=="ap" then
  local value=optional("hostapd."..iface,"get_status",{})
  return {ready=value.status=="ENABLED"}
 end
 local text=read("wpa_cli -i "..q(iface).." status")
 local state=text:match("\nwpa_state=([^\r\n]+)") or text:match("^wpa_state=([^\r\n]+)")
 local bssid=text:match("\nbssid=([^\r\n]+)") or text:match("^bssid=([^\r\n]+)")
 return {ready=state=="COMPLETED",bssid=bssid or ""}
end
local function run()
 if req.action=="inspect" then return inspect() end
 if req.action=="session" then return session() end
 if req.action=="stage" then return stage() end
 if req.action=="status" then return status() end
 if req.action=="revision" then return {revision=revision()} end
 if req.action=="runtime" then
  local rs=rpc("network.wireless","status",{})[req.radio] or {};local active={}
  for _,iface in ipairs(rs.interfaces or {}) do
   if rs.up==true and not rs.pending and optional("network.device","status",{name=iface.ifname}).up==true then active[#active+1]=iface.section end
  end
  return {active=active}
 end
 if req.action=="scan" then
  if type(req.interface)~="string" or not req.interface:match("^[%w_.:%-]+$") then fail("radio") end
  return rpc("iwinfo","scan",{device=req.interface})
 end
 if req.action=="finish" then
  local method=req.confirm and "confirm" or "rollback"
  local _,err=bus:call("uci",method,{ubus_rpc_session=sid()})
  if err and not (req.unapplied and err==5) then fail("recovery") end
  rpc("session","destroy",{ubus_rpc_session=sid()})
  return {finished=true}
 end
 fail("action")
end
local ok,result=pcall(run)
bus:close()
if ok then io.write(json.stringify({ok=true,result=result}))
else io.write(json.stringify({ok=false,code=type(result)=="table" and result.code or "internal"})) end
'''

PROBE = r'''
for key in uci ubus iw wpa_cli hostapd wpa_supplicant rpcd; do
 if command -v "$key" >/dev/null 2>&1; then printf '%s=1\n' "$key";else printf '%s=0\n' "$key";fi
done
for key in uci session iwinfo network.wireless;do
 if ubus list "$key" 2>/dev/null | grep -Fx "$key" >/dev/null 2>&1;then printf 'bus_%s=1\n' "$key";else printf 'bus_%s=0\n' "$key";fi
done
module=0;test -f /usr/lib/rpcd/iwinfo.so && module=1;printf 'iwinfo_module=%s\n' "$module"
for feature in sae acs 11ac 11ax 11be;do
 if hostapd -v"$feature" >/dev/null 2>&1;then printf 'ap_%s=1\n' "$feature";else printf 'ap_%s=0\n' "$feature";fi
done
if wpa_supplicant -vsae >/dev/null 2>&1;then printf 'sta_sae=1\n';else printf 'sta_sae=0\n';fi
rpcmethods=$(ubus -v list uci 2>/dev/null)
rollback=1
for method in apply confirm rollback;do
 case "$rpcmethods" in *\"$method\"*) :;; *) rollback=0;; esac
done
printf 'rollback=%s\n' "$rollback" 
'''

def wireless_command(action, lua_bin="lua", **values):
    """JSON 与 shell 双层隔离请求；长脚本由公共执行器经标准输入传输。"""
    if lua_bin not in _LUA_BINS:
        raise ValueError("不支持的 Lua 解释器。")
    payload = json.dumps(dict(action=action, **values), ensure_ascii=True)
    return lua_bin + " - " + quote_argument(payload) + " <<'WINBOX_WIRELESS_SETUP'\n" + BOOT + "\nWINBOX_WIRELESS_SETUP"
