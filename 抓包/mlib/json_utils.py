import json




def dumps(data, cls=json.JSONEncoder, sort_keys=False, indent=None, **kwargs):
    if 'ensure_ascii' in kwargs:
        return json.dumps(data, **kwargs, cls=cls, sort_keys=sort_keys, indent=indent)
    else:
        return json.dumps(data, **kwargs, cls=cls, ensure_ascii=False, sort_keys=sort_keys, indent=indent)


def save_json(filepath, data, cls=json.JSONEncoder, sort_keys=False, indent=None, **kwargs):
    """
        将数据覆盖创建写入到指定json文件
        :param filepath: 写出文件路径
        :param data: 写出的数据
        :param sort_keys: 对输出排序格式化
        :param indent: 缩进
        :return: None
        """
    # 目的是为了不保存密码
    if data.get("name") == "network_manager":
        data["config"]["pmkid"]["openwrt"]["ssh"]["password"] = ""
    with open(filepath, "w", encoding="utf8") as f:
        if 'ensure_ascii' in kwargs:
            json.dump(data, f, **kwargs, cls=cls, sort_keys=sort_keys, indent=indent)
        else:
            json.dump(data, f, **kwargs, cls=cls, ensure_ascii=False, sort_keys=sort_keys, indent=indent)


def load_json(filepath):
    """
       读取指定路径的json文件数据
       :param filepath: 读取文件路径
       :return: data
       """
    with open(filepath, "r", encoding="utf8") as f:
        return json.load(f)
