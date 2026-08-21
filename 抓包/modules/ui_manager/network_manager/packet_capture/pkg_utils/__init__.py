__all__ = [
    'AbstractPackageManagement',
    'AptPackageManager',
    'OpkgPackageManager',
    'OpkgUtils',
    'PackageManagerType',
    'PackageManagerFactory',
]

import unittest

from .abstract_package_management import AbstractPackageManagement
from .apt_package_manager import AptPackageManager
from .opkg_package_manager import OpkgPackageManager, OpkgUtils


class PackageManagerType:
    Apt = 'apt'
    Opkg = 'opkg'


class PackageManagerFactory:
    def create(self, type_, ssh_warp=None) -> AbstractPackageManagement:
        if type_ == PackageManagerType.Apt:
            return AptPackageManager()
        elif type_ == PackageManagerType.Opkg:
            if ssh_warp is None:
                raise TypeError(
                    "ssh_warp arg type need is SSHClientWarp not {}".format(type(ssh_warp).__name__))
            return OpkgPackageManager(ssh_warp)
        else:
            raise TypeError("type_ arg type need is PackageManagerType")


class PackageManagerTestCase(unittest.TestCase):
    def __init__(self, *args, **kwargs):
        super(PackageManagerTestCase, self).__init__(*args, **kwargs)
        self.pm_factory = PackageManagerFactory()
        from utils import Utils
        Utils.password = ' '

    def test_apt_is_installed(self):
        apt = self.pm_factory.create(PackageManagerType.Apt)
        self.assertTrue(apt.is_installed('apt'))
        self.assertTrue(apt.is_installed('xed'))

    def test_apt_update_list(self):
        apt = self.pm_factory.create(PackageManagerType.Apt)
        apt.update_list()

    def test_apt_download(self):
        apt = self.pm_factory.create(PackageManagerType.Apt)
        result = apt.download('fish', '/tmp/fish')
        self.assertTrue(result[0])


if __name__ == "__main__":
    unittest.main()
