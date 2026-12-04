"""示例扩展的处理函数。

约定：manifest 里 `handler` 写成 "文件名:函数名"，函数可以同步也可以 async，
参数按 manifest 里声明的 parameters 以关键字传进来；返回字符串（或 dict/list，
会被转成 JSON）作为工具结果给模型看。
"""

from __future__ import annotations

import time


def hello(who: str = "你") -> str:
    return f"你好，{who}！这是来自扩展 hello 的问候（{time.strftime('%H:%M:%S')}）。"
