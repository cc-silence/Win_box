import copy


class UndoQueue:
    """
    UndoQueue([{undo},{undo},...])
    简单的值记录类，可以在需要的时候还原上一次的操作值

    """

    def __init__(self, name="UndoQueue"):
        self._name = name
        self._undo_queues = []

    def push(self, data, property, value=None, get=None, set=None, submit=True):
        """
        向撤销队列添加一个修改
        :param data: 获取属性的数据
        :type data: 'AnyType'
        :param property: 数据中的属性标识
        :type property: str
        :param value: 属性修改的数据
        :type value: 'AnyType'
        :param get: 获取属性的方法
        :type get: function[dict,AnyType,str]
        :param set: 修改属性的方法
        :type set: function[dict,AnyType,str,AnyType]
        :param submit: 是否立即提交当属性修改
        :type submit: bool
        """
        modify = {}
        modify['data'] = data
        modify['property'] = property
        if get:
            modify['value'] = get(modify, data, property)
        else:
            if isinstance(data, dict):
                modify['value'] = data[property]
            else:
                modify['value'] = copy.deepcopy(getattr(data, property))
        modify['set'] = set

        self._undo_queues.append(modify)
        if submit:
            if set:
                set(modify, data, property, value)
            else:
                if isinstance(data, dict):
                    data[property] = value
                else:
                    setattr(data, property, value)

    def undo(self, degree=0):
        """
        撤销指定的步数
        :param degree: 撤销深度，0为撤销所有
        :type degree: int
        """
        if not degree:
            degree = len(self._undo_queues)
        while degree and self._undo_queues:
            undo = self._undo_queues.pop()
            try:
                data = undo.get('data')
                property = undo.get('property')
                value = undo.get('value')
                set = undo.get('set')
                if set:
                    set(undo, data, property, value)
                else:
                    if isinstance(data, dict):
                        data[property] = value
                    else:
                        setattr(data, property, value)
            except:
                pass
            degree -= 1

    def clear(self):
        """
        清空撤销队列，并且不撤销
        """
        self._undo_queues.clear()

    def empty(self):
        """
        :return: 返回队列是否为空
        :rtype: bool
        """
        return bool(not self._undo_queues)


class AutoUndoQueue(UndoQueue):
    """该对象释放时会自动执行撤销队列"""

    def __del__(self):
        self.undo()


class UndoQueueManager:
    """
    UndoQueue{"name":Undo(),...]}
    简单的值记录管理类
    """

    def __init__(self):
        self._undo_queues = {}

    def create(self, name: "string") -> "UndoQueue":
        """
        新建一个UndoQueue对象并返回该对象
        该对象不会被管理器管理
        :param name: UndoQueue的标识名称
        :type name: string
        :return: 创建的UndoQueue对象
        :rtype: UndoQueue
        """
        return UndoQueue(name)

    def new(self, name: "string") -> "UndoQueue":
        """
        新建一个UndoQueue对象并返回该对象
        如果给定name的UndoQueue对象已经存在，
        则会使用新的对象覆盖掉旧的。
        :param name: UndoQueue的标识名称
        :type name: string
        :return: 创建的UndoQueue对象
        :rtype: UndoQueue
        """
        undo_queue = self.create(name)
        self._undo_queues[name] = undo_queue
        return undo_queue

    def request(self, name: 'string') -> "UndoQueue":
        """
        返回请求的对象，如果对象不存在则创建
        :param name:
        :return:
        """
        undo_queue = self.get(name)
        if undo_queue is None:
            undo_queue = self.new(name)
        return undo_queue

    def get(self, name: "string") -> "UndoQueue":
        """
        获取指定名称的Undo对象没有则返回None
        :param name:
        :return:
        """
        return self._undo_queues.get(name)

    def undo(self, name=None, degree=0) -> None:
        """
        撤销指定名称的UndoQueue对象的指定步数修改
        :param name: UndoQueue对象名称
        :type name: string
        :param degree: 撤销数量，默认为0则撤销所有
        :return: None
        :rtype: None
        """
        if name:
            undo_queue = self.get(name)
            if undo_queue:
                undo_queue.undo(degree)
            else:
                print("UndoError: Get {} Failed! \n"
                      "Maybe because it hasn't been created yet.".format(name))
        else:
            for undo_queue in self._undo_queues.values():
                undo_queue.undo(degree)

    def undo_all(self):
        for key in self.keys():
            self.undo(key)

    def pop(self, key: 'string') -> "UndoQueue":
        """
        取出指定key的UndoQueue对象，从管理器删除，并返回该对象
        :param key: 删除的对象名
        :type key: string
        :return: 被取出的对象
        :rtype: UndoQueue
        """
        if key in self._undo_queues:
            return self._undo_queues.pop(key)

    def remove(self, name) -> None:
        """
        从管理器中删除指定的UndoQueue对象
        :param name: 对象名称
        :return: None
        :rtype: None
        """
        if name in self._undo_queues:
            del self._undo_queues[name]

    def clear(self) -> None:
        """
        清空整个管理器
        :return: None
        :rtype: None
        """
        self._undo_queues.clear()

    def keys(self):
        return self._undo_queues.keys()

    def values(self):
        self._undo_queues.values()

    def items(self):
        self._undo_queues.items()

    def __getitem__(self, item):
        return self._undo_queues[item]
