import typing
from abc import abstractmethod

from modules.ui_manager.network_manager.packet_capture.joblib import PCErrorCodes, check_packages, ReportType
from modules.ui_manager.network_manager.packet_capture.public.openwrt import OPCContext


class EnvCheckBase:
    name: str
    apt_packages = []
    opkg_packages = ['aircrack-ng']

    @classmethod
    @abstractmethod
    def use(cls, context: OPCContext):
        return True

    @classmethod
    @abstractmethod
    def get_apt_dependent(cls, context: OPCContext):
        """
        检测抓包所需apt依赖，返回没有安装的依赖
        :param context:
        :return:
        """

    @classmethod
    @abstractmethod
    def get_opkg_dependent(cls, context: OPCContext):
        """
        检测抓包所需opkg依赖，返回没有安装的依赖
        :param context:
        :return:
        """

    @classmethod
    def get_dependent(cls, context: OPCContext) -> typing.List[str]:
        """
        检测抓包所需依赖，返回没有安装的依赖
        :param context:
        :return:
        """
        result = []
        result.extend(cls.get_apt_dependent(context))
        result.extend(cls.get_opkg_dependent(context))
        return result

    @classmethod
    def check_apt_support(cls, context: OPCContext, packages):
        """
        检查apt软件源中是否存在需要下载的包
        :param packages:
        :return:
        """

        undiscovered_packages = set(cls.apt_packages).intersection(packages)
        if undiscovered_packages:
            context.warning(
                "你的系统中未找到{}的如下软件包的下载地址：{}".format(
                    cls.name,
                    (',\n'.join(undiscovered_packages))
                )
            )

            context.report(ReportType.Warning, f"下载依赖时在你的系统中未找到{cls.name}的部分依赖，\n"
                                               "具体见控制台，\n"
                                               "这可能时因为网速原因导致未能成功更新你的软件源列表，\n"
                                               f"你可以再次尝试下载，若多次失败请禁用{cls.name}功能！")

    @classmethod
    def check_opkg_support(cls, context: OPCContext, packages):
        """
        检查opkg软件源中是否存在需要下载的包
        :param packages:
        :return:
        """
        undiscovered_packages = set(cls.opkg_packages).intersection(packages)
        if undiscovered_packages:
            context.warning(
                "你的路由器中未找到{}的如下软件包的下载地址：{}".format(
                    cls.name,
                    (',\n'.join(undiscovered_packages))
                )
            )
            context.report(ReportType.Warning, f"下载依赖时在你的路由器中未找到{cls.name}的部分依赖，\n"
                                               "具体见控制台，\n"
                                               "这可能时因为网速原因导致未能成功更新你的软件源列表，\n"
                                               f"你可以再次尝试下载，若多次失败请禁用{cls.name}功能！")

    @classmethod
    def check_package(cls, context: OPCContext, package_dirs):
        return check_packages(cls.get_dependent(context), package_dirs)

    @classmethod
    def check_install(cls, context: OPCContext):
        apt_packages = cls.get_apt_dependent(context)
        opkg_packages = cls.get_opkg_dependent(context)
        for apt_package in apt_packages:
            context.warning(f"Ubuntu中未安装 {apt_package}，请尝试使用薄荷路由器抓包设置中的下载功能进行下载安装。")

        for opkg_package in opkg_packages:
            context.warning(f"Openwrt中未安装 {opkg_package}，请尝试使用薄荷路由器抓包设置中的下载功能进行下载安装。")
        return bool(not apt_packages and not opkg_packages)

    @classmethod
    def check_opkg_install_error(cls, context: OPCContext, result: str):
        pass

    @classmethod
    def check_apt_install_error(cls, context: OPCContext, result: str):
        pass

    @classmethod
    @abstractmethod
    def check_environmental(cls, context: OPCContext) -> typing.List[PCErrorCodes]:
        """
           检查抓包环境是否正常
           :param context: 当前抓包上下文
           :return: 包含转包环境错误代码的flags标志
           :rtype: PCErrorCodes
           """
        pass
