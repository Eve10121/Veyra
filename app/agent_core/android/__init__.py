"""安卓操作能力：让机器人真的能点手机。

分层：
    adb        —— 通过 adb 截图、点按、滑动、输入
    uitree     —— 解析 uiautomator 的控件树，给模型一份「屏幕上有啥」
    imageutil  —— 截图压到合适大小（Pillow 可选）
    vision     —— 多模态模型看图决策
    actions    —— 模型的 JSON 动作 → 校验 → 执行
    agent      —— 上面这些拼成一个「看-想-做」的循环
"""
