"""应用层可识别的冲突异常。"""


class TaskConflict(ValueError):
    """任务版本已被其他进程推进。"""
