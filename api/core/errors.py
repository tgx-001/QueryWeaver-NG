"""text2sql API 的自定义异常。"""

# 内部错误异常
class InternalError(Exception):
    """用于内部错误的自定义异常。"""

# 图未找到异常
class GraphNotFoundError(Exception):
    """用于图未找到错误的自定义异常。"""

# 错误参数异常
class InvalidArgumentError(Exception):
    """用于无效参数错误的自定义异常。"""
