"""
简化正则表达式
操作符:
	space	与 (AND)
	|	或 (OR)
	!	非 (NOT)
	< >	分组
	" "	搜索引号内的词组.

通配符:
	*	匹配 0 个或多个字符.
	?	匹配 1 个字符.
"""
__all__ = ["ematch", 'translate', "compile", "Flags", "I", "L", "M", "S", "T", "U", "A", "X"]
import os
import re
import functools


import typing
from collections import namedtuple

I = re.I
L = re.L
M = re.M
S = re.S
T = re.T
U = re.U
A = re.A
X = re.X

Flags = I

sep = os.sep * 2 if os.name == 'nt' else os.sep

Symbol = namedtuple('Symbol', ['left', 'right'])


class Rule:
    def __init__(self, rules, flags=0):
        self.__rules = rules.copy()
        self.flags = flags

    def __len__(self):
        return len(self.__rules)

    def __getitem__(self, item):
        return self.__rules[item]

    def match(self, rule, name):
        return re.match(rule, name, flags=self.flags)

    def fullmatch(self, rule, name):
        return re.fullmatch(rule, name, flags=self.flags)

    def search(self, rule, name):
        return re.search(rule, name, flags=self.flags)

    @typing.overload
    def ematch(self, name: str) -> "bool":
        pass

    def ematch(self, *args, **kwargs):
        return ematch(self, *args, **kwargs)

    @property
    def rules(self):
        return self.__rules.copy()

    def __del__(self):
        del self.__rules


class CompileRule:
    def __init__(self, rules: "Rule", flags=0):
        self.__rules = []
        for rule in rules:
            k, v = rule
            if k == 'grouping':
                self.__rules.append([k, CompileRule(v, flags)])
            else:
                self.__rules.append([k, re.compile(v, flags)])

    def __len__(self):
        return len(self.__rules)

    def __getitem__(self, item):
        return self.__rules[item]

    def match(self, rule, name):
        return rule.match(name)

    def fullmatch(self, rule, name):
        return rule.fullmatch(name)

    def search(self, rule, name):
        return rule.search(name)

    @typing.overload
    def ematch(self, name: str) -> "bool":
        pass

    def ematch(self, *args, **kwargs):
        return ematch(self, *args, **kwargs)

    @property
    def rules(self):
        return self.__rules.copy()

    def __del__(self):
        del self.__rules


def _pair_group(start: int, end: int, string: str, symbol: Symbol):
    symbols = [symbol.left]
    j = start
    n = end
    while j < n and symbols:
        if string[j:].startswith(symbol.left):
            symbols.append(symbol.left)
            j += len(symbol.left)
            continue
        elif string[j:].startswith(symbol.right):
            symbols.pop()
            if not symbols:
                break
            j += len(symbol.left)
            continue
        j += 1
    return j


def translate(pat, flags=0) -> "Rule":
    special = False
    i, n = 0, len(pat)

    rules = []
    res = ''
    while i < n:
        c = pat[i]
        i = i + 1
        if c == ' ':  # AND
            j = i
            while j < n and pat[j] == ' ':
                j += 1
            if not special:
                res = ".*%s.*" % res
            rules.append(["and", res])
            res = ""
            i = j
        elif c == '|':  # OR
            j = i
            while j < n and pat[j] == ' ':
                j += 1
            if res:
                if not special:
                    res = ".*%s.*" % res
                rules.append(["and", res])
            rules.append(["or", ""])
            res = ""
            i = j
        elif c == '!' and (i - 1 <= 0 or pat[i - 2] in [' ', '|']):  # NOT
            j = i
            while j < n and pat[j] not in ["|", " "]:
                j += 1

            x = i
            while x < n and pat[x] == '!':
                x += 1
            is_not = (x + 1 - i) % 2

            if is_not:
                stuff = pat[i + (x - i):j]
                stuff = re.sub(r'([\.\(\)\\\[\]\{\}\*\+])', r'\\\1', stuff)
                stuff = ["not", "(?!.*%s.*)" % stuff]
                rules.append(stuff)
                i = j + 1
            else:
                stuff = pat[i + (x - i):j]
                res += stuff
                i = j
        elif c == '<':  # 分组
            j = _pair_group(i, n, pat, Symbol('<', '>'))
            if j >= n:
                res += '\\<'
            else:
                if res:
                    if not special:
                        res = ".*%s.*" % res
                    rules.append(["and", res])
                res = ""
                rules.append(["grouping", translate(pat[i:j])])

                j = j + 1

                while j < n and pat[j] == ' ':
                    j += 1
                i = j
        elif c == '*':  # 通配符
            special = True
            res += '.*'
        elif c == '"':
            j = i
            while j < n and pat[j] != '"':
                j += 1
            if j >= n:
                res += ''
            else:
                stuff = pat[i:j]
                res += re.sub(r'([\.\(\)\\\[\]\{\}\*\+])', r'\\\1', stuff)
                i = j + 1
        elif c == '?':  # 通配符
            special = True
            res += '.'
        elif c == ":":
            if i + 3 <= n and pat[i - 1:i + 3] == ':re(':
                j = _pair_group(i + 3, n, pat, Symbol('(', ')'))
                if j >= n:
                    res += ':'
                    i = i + 1
                else:
                    stuff = pat[i + 3:j]
                    if re.match(r"[^\\]*(\.).*|[^\\]*(\*).*|[^\\]*(\[.*[^\\]\]).*|[!\\]*(\{.*[^\\]\}).*", stuff):
                        special = True
                    res += stuff

                    i = j + 1
            else:
                res += ':'
        else:
            res += re.sub(r'([\.\(\)\\\[\]\{\}])', r'\\\1', c)

    if res:
        if not special:
            res = ".*%s.*" % res
        rules.append(["original", res])
    return Rule(rules, flags)


def compile(pat, flags=0) -> "CompileRule":
    return CompileRule(translate(pat), flags)


def ematch_ex(rules: "Rule|CompileRule", name) -> "bool":
    last_state = ''
    last_res = True

    for rule in rules:
        k, v = rule

        if k == 'not':
            res = rules.match(v, name) is not None
        elif k == 'grouping':
            res = ematch_ex(v, name)
        elif k != 'or':
            res = rules.fullmatch(v, name) is not None

        if k == 'or':
            last_state = 'or'
            # last_res |= False # res
        else:
            if last_state == '':
                last_res &= res
            elif last_state == 'or':
                last_res |= res
            else:
                last_res &= res
            last_state = k
        # print(rule)
        # print(res)
    return last_res


@typing.overload
def ematch(pat: str, name: str, flags=I) -> "bool":
    pass


@typing.overload
def ematch(pat: Rule, name: str) -> "bool":
    pass


@typing.overload
def ematch(pat: CompileRule, name: str) -> "bool":
    pass


@functools.singledispatch
def ematch(pat, name, flags=I) -> "bool":
    pass


@ematch.register(str)
def _ematch(pat: "str", name: "str", flags=I) -> "bool":
    """

    :param pat: 字符串规则
    :param name:
    :return:
    """
    rules = translate(pat)
    rules: Rule
    rules.flags = flags
    return ematch_ex(rules, name)


@ematch.register(Rule)
def _ematch(rules: "Rule", name: "str") -> "bool":
    """

    :param rules: 过滤规则
    :param name:
    :return:
    """
    rules: Rule
    return ematch_ex(rules, name)


@ematch.register(CompileRule)
def _ematch(rules: "CompileRule", name: "str") -> "bool":
    """

    :param rules: 编译好的规则
    :param name:
    :return:
    """
    rules: CompileRule
    return ematch_ex(rules, name)


if __name__ == "__main__":
    MATCH_DIR_FILE = lambda dirname, suffix: ':re(^{}(?!.*{}).*\.{})'.format(dirname.rstrip("/\\") + sep, sep,
                                                                             suffix)
    rule = translate(r'hcxdumptool',re.I)
    print(ematch(rule, 'hcxdumptool'))
