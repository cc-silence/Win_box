"""抓包结果验证和格式转换边界。"""


class CaptureResultConverter:
    """验证 PCAPNG/CAP并生成 22000；转换失败时不得删除原始包。

    converter_path 可为空，表示当前仅保留原始包。架构阶段不假定存在不受官方支持的
    Windows hcxtools 二进制，后续可接远端转换器或经过验证的外部工具。
    """

    def __init__(self, converter_path=""):
        self.converter_path = str(converter_path or "")

    @property
    def available(self):
        """返回是否已配置转换器路径；不检查或执行文件。"""

        return bool(self.converter_path)
