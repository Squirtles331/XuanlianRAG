"""注释门禁负例：模块中部出现裸字符串伪注释。"""

"Pseudo comment string here, not a docstring."


def ok_fn():
    """正常函数。

    返回: int。
    """
    return 0
