import enum

from mlib.shell_exec import ShellExec
from utils import Utils


class UfwIOMode:
    Allow = "allow"
    Deny = "deny"
    Reject = "reject"


class UfwRuleMode:
    Allow = "allow"
    Deny = "deny"
    Reject = "reject"
    Limit = "limit"


class UfwRuleType:
    Out = 'out'
    In = 'in'
    All = 'all'


class UfwIOType:
    Inbound = 'incoming'
    Outbound = 'outgoing'


class UfwUtils:
    @staticmethod
    def enable():
        ShellExec.sudo_exec('ufw enable')

    @staticmethod
    def disable():
        ShellExec.sudo_exec('ufw disable')

    @classmethod
    def add_rule(cls, mode: str, port: int, from_: str = None, to_: str = None, type_=None, comment: str = None):
        types = []
        if not from_:
            from_ = 'any'
        if not to_:
            to_ = 'any'
        if type_ is None or type_ == UfwRuleType.All:
            types.append(UfwRuleType.Out)
            types.append(UfwRuleType.In)
        else:
            types.append(type_)
        if not comment:
            comment = '-'
        for type_ in types:
            ShellExec.sudo_exec(f'ufw {mode} {type_} from {from_} to {to_} port {port} proto tcp comment {comment}')

    @classmethod
    def del_rule(cls, mode: str, port: int, from_: str = None, to_: str = None, type_=None, comment: str = None):
        types = []
        if not from_:
            from_ = 'any'
        if not to_:
            to_ = 'any'
        if type_ is None or type_ == UfwRuleType.All:
            types.append(UfwRuleType.Out)
            types.append(UfwRuleType.In)
        else:
            types.append(type_)
        if not comment:
            comment = '-'
        for type_ in types:
            ShellExec.sudo_exec(
                f'ufw {mode} delete {type_} from {from_} to {to_} port {port} proto tcp comment {comment}')

    @classmethod
    def set_inbound(cls, mode: str):
        cls._set_io_bound('incoming', mode)

    @classmethod
    def set_outbound(cls, mode: str):
        cls._set_io_bound('outgoing', mode)

    @staticmethod
    def _set_io_bound(_type, mode):
        ShellExec.sudo_exec(f'ufw default {_type} {mode}')


if __name__ == '__main__':
    Utils.password = ' '
    UfwUtils.add_rule(UfwRuleMode.Allow, 123)
