# 通用 MCP 服务

Veyra 的「扩展 → MCP 服务」可以接入任意外部 MCP Server（文件系统、Obsidian、Playwright、GitHub、数据库等）。

## 怎么加

1. 打开「扩展」页，切到「MCP 服务」。
2. 填表单，或直接粘贴 Claude Desktop / Cursor 的 `mcpServers` JSON 导入。
3. 点服务卡片上的「测试连接」：会拉起进程、执行 `initialize` + `tools/list`，把工具缓存下来。
4. 只有测试成功（或之前已有缓存）后，工具才会挂给模型；新加的 Server 不会拖慢启动。

最小配置：

```json
{
  "mcpServers": {
    "filesystem": {
      "enabled": true,
      "transport": "stdio",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "D:/Notes"],
      "risk": "confirm",
      "chat_safe": false,
      "disabled_tools": ["delete_file"]
    }
  }
}
```

## 字段

| 字段 | 说明 |
|---|---|
| `enabled` | 是否启用 |
| `transport` | `stdio`（本地子进程）或 `http`（Streamable HTTP） |
| `command` / `args` / `cwd` | stdio 的启动命令、参数、工作目录 |
| `url` | HTTP 的 MCP 地址 |
| `env` / `headers` | 环境变量 / HTTP 头；支持 `${ENV_VAR}` 引用 `.env` 或系统环境变量 |
| `timeout_seconds` | 单次工具调用超时，1–600 秒 |
| `risk` | `safe` 直接执行；`confirm` 受「习惯 → 电脑操作 → 执行高危工具前先问我」控制 |
| `chat_safe` | 是否在「对话」模式暴露（默认只在「工作任务」） |
| `disabled_tools` | 禁用的原始子工具名列表 |

## 工具命名

外部工具统一映射为：

```text
mcp_<server>__<tool>
```

调用时自动还原为 MCP Server 的原始工具名；超过 64 字符会截断并带短哈希。参数 schema 直接透传 `inputSchema`，图片结果会自动转成 Veyra 的 `(文本, png, 是否发送)`。

## 存储与备份

- 配置：`data/config/mcp_servers.json`
- 工具缓存：`data/config/mcp_tools_cache.json`
- 备份时 `env` / `headers` 里的明文会被打码，只保留 `${VAR}` 引用；建议敏感值一律用 `${ENV_VAR}`。

## 安全

运行 MCP Server 等于允许它在你的机器上执行命令。只接可信来源；危险服务建议 `risk: "confirm"` 并禁用危险子工具。默认的免确认行为见「习惯 → 电脑操作」里的「执行高危工具前先问我」开关。
