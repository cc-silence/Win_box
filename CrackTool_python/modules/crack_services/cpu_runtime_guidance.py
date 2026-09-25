"""依据已检测硬件生成官方 CPU OpenCL 指引；不把厂商名称当兼容证明。"""

INTEL_GUIDE = "https://github.com/intel/llvm/blob/sycl/sycl/doc/GetStartedGuide.md#install-low-level-runtime"
INTEL_DOWNLOADS = "https://github.com/intel/llvm/blob/sycl/devops/dependencies.json"
INTEL_REQUIREMENTS = "https://www.intel.com/content/www/us/en/developer/articles/system-requirements/opencl-cpu-runtime.html"
POCL_WINDOWS = "https://github.com/pocl/pocl/blob/main/doc/sphinx/source/windows.rst"


def host_detection_notes(host):
    """生成完整 CPU 型号和系统版本文本，未知字段不从显卡型号推断。"""

    return (f"本机 CPU：{host.cpu_model or '未知'}；厂商标识：{host.cpu_vendor or '未知'}。\n"
            f"操作系统：{host.windows_version or '未知'}；系统架构：{host.architecture}。",
            *host.errors)


def cpu_runtime_guidance(host):
    """返回无 CPU 设备时的人工安装指引；不下载、不安装、不推荐未经核实的包。"""

    notes = ["未检测到 Type: CPU 的 OpenCL 设备。物理 CPU 存在不等于 CPU OpenCL 可用；"
             "显卡的 OpenCL/CUDA/HIP 运行时不能充当 CPU 运行时。"]
    if host.cpu_vendor == "GenuineIntel" and host.architecture == "x64":
        notes.append(
            "检测到 Intel x64 CPU。兼容性待核实：WinBox 尚未确认上述具体型号与 Windows 版本"
            "在当前 Intel CPU OpenCL 运行时支持清单内；新款 Core/Core Ultra 也不能仅凭品牌判为支持。"
            "请先按已显示的型号、系统版本核对官方系统要求；页面不可访问或未明确支持时，不建议安装旧包试错。\n"
            f"Intel 官方系统要求：{INTEL_REQUIREMENTS}\n"
            f"Intel 官方 Windows 安装说明：{INTEL_GUIDE}\n"
            f"官方运行时下载索引（windows.oclcpu 与 windows.tbb）：{INTEL_DOWNLOADS}\n"
            "仅在确认支持后，按该说明下载并解压 Windows CPU OpenCL 与配套 TBB，"
            "由用户以管理员身份运行包内 install.bat 并传入 TBB 路径；ICD 清理选 N，保留其他厂商设备。"
            "如同时需要安装 Intel GPU 运行时，官方要求先装 GPU 再装 CPU。"
            "此索引是 Intel 开发测试依赖，并非所有处理器的通用兼容认证。")
    else:
        vendor = "AMD" if host.cpu_vendor == "AuthenticAMD" else "当前"
        notes.append(
            f"尚未核实适用于上述 {vendor} CPU、Windows 版本及架构的官方 CPU OpenCL 安装包。"
            "不能将 Intel CPU 运行时或 AMD 显卡驱动当作兼容的 CPU 安装方案。"
            "PoCL 官方提供 Windows 源码构建说明，但不等于可直接安装、已验证适用于本机的运行时；"
            "其中构建示例也不保证现有 hashcat 能通过 ICD 发现设备。请由运行时维护方核实本机兼容性。\n"
            f"PoCL 官方 Windows 说明：{POCL_WINDOWS}")
    notes.append(
        "官方地址可在信息窗口选中复制到浏览器。WinBox 不会自动安装、修改系统或切换到 GPU。"
        "手动安装兼容运行时后，按安装器要求重启，再回到跑包设置点击“检测设备”；"
        "只有新的 hashcat -I 输出出现 Type: CPU 才表示 CPU 已被识别，安装完成本身不算成功。"
        "仍无 CPU 时请核对安装版本、ICD 注册及下方探测原文；虚拟机显示的是来宾系统可见硬件。")
    return tuple(notes)
