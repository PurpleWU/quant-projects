# 零依赖实现 MCP Server：用 450 行标准库跑通 tools/call

> 发布平台：掘金｜栏目：建站日志｜标签：`MCP` `Python` `JSON-RPC` `AI Agent`
> 改写说明：v2。去掉"本文重点""要诚实说边界"这类自我提示，三个坑改成不等长，结尾不升华。

---

我想在 Cursor 里打一句话："518880 最近 20 天涨了多少"，然后让它自己去我本地那四个项目里取数。

MCP 就是干这个的。官方 Python SDK 我装了，也翻了两天源码，最后决定自己写。

现在这个包 `dependencies = []`，450 行，30 个测试。

## 我为什么不用官方 SDK

主要是这套东西的体量不值得引一个 SDK。

协议核心就三个方法，我全部代码里，协议分发部分不到 40 行。为了这点东西引一堆依赖，还要绑一个异步运行时——我的工具全是"拉子进程、读 stdout"，本来就是同步的，硬套 async 只会让出错时的排查变难。

第三个原因是分发。客户机器上 `pip install` 不用等任何东西，装上就能跑。

但这条不适用于所有人。如果你要做 `resources`、`prompts`、`sampling`、流式进度，去用 SDK，别自己造。我只做了 `tools`。

## 协议只有三个方法

stdio 传输是 NDJSON：每行一个 JSON-RPC 2.0 消息，不是 JSON 数组。

```
客户端 → {"jsonrpc":"2.0","id":1,"method":"initialize","params":{...}}
服务端 → {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05",
          "capabilities":{"tools":{}},"serverInfo":{"name":"invest-mcp","version":"0.1.0"}}}

客户端 → {"jsonrpc":"2.0","id":2,"method":"tools/list"}
服务端 → {"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":...,"inputSchema":...}]}}

客户端 → {"jsonrpc":"2.0","id":3,"method":"tools/call",
          "params":{"name":"get_market_data","arguments":{"symbol":"518880"}}}
服务端 → {"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"..."}],
          "isError":false}}
```

分发就这么多：

```python
PROTOCOL_VERSION = "2024-11-05"
PARSE_ERROR, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32601, -32602

def handle(self, request: dict) -> dict | None:
    method = request.get("method")
    rid = request.get("id")
    params = request.get("params") or {}

    # 没有 id 的是 notification，按规范不响应
    if rid is None:
        return None

    if method == "initialize":
        return _ok(rid, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "invest-mcp", "version": "0.1.0"},
        })
    if method == "tools/list":
        return _ok(rid, {"tools": tool_schemas()})
    if method == "tools/call":
        return _ok(rid, self._call_tool(params))
    return _err(rid, METHOD_NOT_FOUND, f"Method not found: {method}")
```

主循环比上面还短：

```python
def serve(self, stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        resp = self.handle_line(line)
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()          # 必须 flush，否则客户端一直等
    return 0
```

两个地方我当时调了一会儿：`flush()` 不写的话客户端会挂在那里等，症状是"连上了但没反应"；`ensure_ascii=False` 不写的话，中文工具描述会变成一堆 `\uXXXX`。

## 工具声明和执行要分开

工具表里同时放了给模型看的东西和给自己用的东西：

```python
TOOLS = [{
    "name": "get_market_data",
    "description": "查行情（唯一事实源，确定性计算）：最新收盘、区间涨跌幅、MA5/20/60。"
                   "标的可传代码（518880 / sh518880）或名称（黄金ETF）。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "symbol": {"type": "string", "description": "标的代码或名称"},
            "start":  {"type": "string", "description": "YYYY-MM-DD，可空"},
        },
        "required": ["symbol"],
    },
    "project": "quant-framework",       # 内部字段，不发给客户端
    "cmd": ["python", "-m", "qframe.mcp_bridge", "market",
            "--symbol", "{symbol}", "--start", "{start}"],
}]

def tool_schemas():
    # 只把 name / description / inputSchema 发出去
    return [{"name": t["name"], "description": t["description"],
             "inputSchema": t["inputSchema"]} for t in TOOLS]
```

`project` 和 `cmd` 是内部实现细节，客户端不需要知道。少发字段，模型少犯错——这一点在工具描述上更明显，描述写得太长，模型反而容易漏参数。

## 三个坑

### 可选参数会留下一个没有值的 `--flag`

`cmd` 模板里 `--start {start}` 是可选参数。调用方没传 `start` 的时候，最直接的写法是跳过这个占位符：

```python
# 错误写法
out.append(part.format(**args))   # KeyError，跳过
```

结果是子进程收到 `["--symbol", "518880", "--start"]`——`--start` 后面没值，argparse 直接报错：

```
error: argument --start: expected one argument
```

要连开关一起丢掉：

```python
def format_args(tool: dict, args: dict) -> list[str]:
    out = []
    for part in tool["cmd"]:
        try:
            out.append(part.format(**{k: v for k, v in args.items() if v is not None}))
        except KeyError:
            # 占位符缺省：把前一个 "--flag" 一起扔掉
            if out and out[-1].startswith("--"):
                out.pop()
            continue
    return out
```

这个 bug 只在"调用方省略可选参数"时出现。我最初的测试每次都把参数填满，跑了很久才发现。

### 你以为的 `python`，不是目标项目那个 `python`

工具是用 `python -m xxx` 拉子进程的。但这台机器上 `PATH` 里的 `python` 可能是 Anaconda 的 3.7，或者系统自带那个——它压根没装目标项目的包。

表现是 `ModuleNotFoundError: No module named 'qframe'`，但你在终端里手动跑是好的，因为你在那个项目的 venv 里。

解决是按 `-m <pkg>` 反查项目根，强制用那个项目的 venv：

```python
def _run_tool_subprocess(cmd, args, timeout=120.0):
    project = _project_root(args)
    real_cmd = cmd
    if cmd in {"python", "python3"} and project is not None:
        venv_py = project / ".venv" / "bin" / "python"
        if venv_py.exists():
            real_cmd = str(venv_py)
    proc = subprocess.run([real_cmd, *args], cwd=str(project),
                          capture_output=True, text=True, timeout=timeout)
    ...
```

### `-m qframe.mcp_bridge` 的包名不是 `qframe.mcp_bridge`

反查项目根的时候，如果你拿整个 `qframe.mcp_bridge` 去匹配，永远匹配不到——目录名是 `qframe`。

取顶层包名：

```python
def _project_root(args):
    i = args.index("-m")
    pkg = args[i + 1].split(".")[0]     # qframe.mcp_bridge → qframe
    roots = {
        "rag_agent": Path.home() / "Projects" / "rag-agent",
        "qframe":    Path.home() / "Projects" / "quant-projects" / "quant-framework",
        ...
    }
    root = roots.get(pkg)
    return root if root and root.exists() else None
```

### 顺带一个：异常不能往外抛

工具执行失败时如果抛出去，客户端看到的是"连接断开"。用户只会觉得这个 MCP 坏了，看不出是哪个工具、为什么失败。

转成规范里的错误结果：

```python
try:
    result = self._runner(argv[0], argv[1:], timeout=120.0)
except Exception as e:
    return {"content": [{"type": "text", "text": f"执行失败：{type(e).__name__}: {e}"}],
            "isError": True}
```

`isError: true` 能让客户端显示"工具失败"，而不是"服务挂了"。这中间的区别，调试的时候体会特别明显。

## 怎么验证

不连客户端也能验：

```bash
.venv/bin/python -m invest_mcp --selftest
```

`--selftest` 会自己跑一遍 `initialize` → `tools/list` → `tools/call`，检查响应结构。

测试分四层，30 个：

| 文件 | 用例 | 测什么 |
|---|---|---|
| `test_protocol.py` | 14 | 三个方法、notification、错误码、非法 JSON |
| `test_tools.py` | 9 | schema 生成、参数校验、`format_args` 的悬空 flag |
| `test_serve.py` | 5 | stdio 主循环、flush、EOF 退出 |
| `test_main.py` | 2 | 参数解析、selftest |

runner 是注入的，生产用子进程，测试传一个假的。协议逻辑只有一份：

```python
def __init__(self, runner: Callable | None = None):
    self._runner = runner or _run_tool_subprocess
```

这样协议层的测试不依赖任何项目、不联网、不花钱。

## 接进 Cursor

`mcp.json`：

```json
{
  "mcpServers": {
    "invest": {
      "command": "/Users/you/Projects/invest-mcp/.venv/bin/python",
      "args": ["-m", "invest_mcp"]
    }
  }
}
```

路径写绝对路径。原因跟上面那个坑一样：GUI 客户端的 `PATH` 和你的 shell 不是一回事。

## 它做不到什么

- 只实现了 `tools`，没做 `resources`、`prompts`、`sampling`
- 没有鉴权，本地 stdio，安全边界就是进程权限。要暴露到网络上必须先加一层认证
- 串行处理，stdio 天然一行一答，长任务会堵住后面的请求
- 超时写死 120 秒，复杂查询可能不够

要是你的场景落在这几条里，去用官方 SDK。

我这边的需求就一句话：本地几个 CLI，包成工具，让模型能调。这个需求下，450 行够了。

---

*代码在本地私有仓，Python 3.12，`dependencies = []`。*
