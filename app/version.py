"""桌面端版本号（唯一来源）。

发版时跟 `mobile/version.json` 一起改：这里改成即将发布的版本号，
`pyproject.toml` 的 `version` 同步；「设置 → 版本与更新」会拿它跟
GitHub Releases 的最新 tag 比较。
"""

from __future__ import annotations

APP_VERSION = "0.1.14"
