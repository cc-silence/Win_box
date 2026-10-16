"""把当前设备快照投影为脱敏诊断，不读取配置、凭据或执行远程操作。"""
import json
from datetime import datetime, timezone
from modules.log_services import sanitized_text


def router_context_json(snapshot, masker, compatible=False):
    """冻结导出时的设备白名单字段；断连时不把残留设备当作当前设备。"""
    status=snapshot.connection_state.value
    context={"schema_version":1,"captured_at":datetime.now(timezone.utc).isoformat(),
             "connection_state":status,"device":None}
    if status=="connected":
        device=snapshot.device
        strings=("model","board_name","distribution","version","revision","target","architecture","package_architecture",
                 "package_manager","kernel_version")
        numbers=("memory_mb","free_memory_mb","free_storage_mb","sftp_available")
        info={key:sanitized_text(getattr(device,key,""),masker) for key in strings}
        info.update({key:getattr(device,key,None) for key in numbers})
        info["radios"]=[{
            "name":sanitized_text(radio.name,masker),"bands":list(radio.bands),
            "driver":sanitized_text(radio.driver,masker),"channel":radio.channel,
            "free":radio.free,"monitor_supported":radio.monitor_supported,
            "interface_count":len(radio.interfaces),
        } for radio in device.radios[:256]]
        context["device"]=info
        context["dependencies"]=[{
            "feature":item.key,"state":item.state.value,
            "detail":sanitized_text(item.detail,masker),
            "missing_packages":[sanitized_text(name,masker) for name in item.missing_packages[:64]],
        } for item in snapshot.dependencies[:64]]
        context["pmkid_tool"]="compatible" if compatible else "original"
    else:
        context["note"]="当前未登录；未附加上次设备信息。"
    return json.dumps(context,ensure_ascii=False,indent=2)
