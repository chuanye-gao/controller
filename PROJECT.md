# PROJECT.md

> 这份文件的目的不是介绍功能，而是让你在**不读完代码**的情况下，仍然能判断一个改动能不能合。
>
> 什么时候该翻它：隔了两周回来、agent 交了一份 diff、想加一个工具、东西坏了不知道从哪儿看。任何一节都不需要按顺序读。

---

## 1. 一段话

`controller` 是一个终端 agent。在某个目录里启动它，它就获得了那个目录作为工作区，然后通过 8 个工具读写文件、检索代码、上网、跑命令，边生成边把思考和回答流式打在终端上。

| 文件 | 行数 | 职责 |
|---|---|---|
| `src/controller/main.py` | ~441 | 对话循环、流式接收、工具轮次、上下文预算 |
| `src/controller/tools.py` | ~736 | 文件工具、路径沙箱、web 工具（其中约 300 行是给模型看的 JSON spec） |
| `src/controller/ui.py` | ~622 | 终端渲染、行编辑、Markdown 流、状态行 |
| `src/controller/shell.py` | ~135 | `run_command` |
| `tests/` | ~830 | 84 个测试，离线，不需要 API key |

代码量不是关注点。关注点是下面第 3 节的**六条不变量**——那个数字才是“你还跟得上吗”的真正指标。

---

## 2. 两个根

| | 跟随 | 内容 |
|---|---|---|
| **Config** | 程序本身（打包后是 exe 旁边，开发时是仓库根） | `.env`，只放 API key |
| **Workspace** | 你启动它的那个 shell 所在目录 | agent 能读写的一切 |

分开是刻意的：`controller.exe` 放在 `C:\A\`，你在 `C:\code\myproject\` 启动它，那么 key 从 `C:\A\.env` 读，文件操作被锁在 `C:\code\myproject\` 里。

实现见 `main._env_path()` 和 `tools.WORKSPACE_ROOT`（模块级常量，**启动时定死**，之后不跟随 `cd`）。

---

## 3. 六条不变量

**这一节是全文最重要的部分。** 其余章节都可以不看，这六条不行。每一个都对应一个真实存在过的 bug。

### 1. 路径不出工作区，密钥不可达

`.env` / `.git` / `.venv` 三个名字，**任何**文件工具都碰不到，包括 `read_file`、`write_file`、`edit_file`、`search_text`、`list_files`。

- 在哪里：`tools._safe_path()`，所有工具的第一步。
- 为什么重要：`.env` 里就是 API key。`_safe_path` 用 `resolve()` 之后再判断包含关系，所以 `../`、绝对路径、符号链接都拦得住。
- 怎么验证：`tests/test_tools.py::test_no_file_tool_can_touch_a_secret` 一次覆盖 5 个工具 × 2 条路径。

⚠️ **这条不覆盖 `run_command`。** shell 能读 `.env`，见第 9 节。

### 2. 写入是原子的

一个文件要么是旧内容，要么是新内容，不存在写了一半的状态。

- 在哪里：`tools._atomic_write()`，写同目录临时文件再 `os.replace()`。**任何写文件的路径都必须经过它。**
- 为什么重要：`Ctrl+C`、崩溃、断电都发生在任意时刻。非原子写在最坏情况下留下一个截断的源文件，而那通常是你唯一的一份。
- 怎么验证：`test_write_file_overwrites_atomically` 在 `os.replace` 调用的一瞬间检查目标文件仍是旧内容。

### 3. 工具失败返回文本，不抛异常

路径逃逸、文件不存在、正则写错、JSON 坏掉、old_string 有歧义——全部变成 `"Error: ..."` 字符串回到模型那里，让它自己纠正。

- 在哪里：每个工具函数自己的 `try/except`；`run_tool()` 的兜底 handler 只应该捕获**程序 bug**，不是正常路径。
- 为什么重要：异常会终止整个 turn，模型没有任何机会自我修正，你只得到一行 `Request failed`。
- 怎么验证：`test_run_tool_reports_bad_json`、`test_no_file_tool_can_touch_a_secret`。
- 例外：`tools._safe_path()` 自己抛 `ValueError`（它是底层原语），由调用方转换。

### 4. 截断必须显眼

`read_file` 超过 100,000 字符时，返回文本以 `[TRUNCATED ...]` 结尾，并且**明确写出“不要把这段写回去”**。UI 上同时显示黄色的 `⚠` 而不是绿色的 `✓`。

- 在哪里：`tools.read_file()` 结尾；`ui._verdict()` 的 `WARN` 分支。
- 为什么重要：这是**曾经存在的一条静默数据丢失路径**。模型读大文件 → 拿到前 10 万字符 → 想改一行 → `write_file` 把截断版本写回去 → 文件后半段永久消失。没有备份、没有 git 兜底、连原子写都没有。
- 现在有双保险：`edit_file` 让“改一行”根本不需要完整内容，截断提示兜住剩下的情况。
- 怎么验证：`test_read_file_marks_truncation_loudly`、`test_verdict_warns_on_a_truncated_read_without_calling_it_a_failure`。

### 5. 消息配对不可破坏

API 要求：带 `tool_calls` 的 assistant 消息之后，必须紧跟每个 call 对应的 `tool` 消息。

- 在哪里：`main._run_tool_rounds()` 的追加顺序；`main._compact()` 只改文本、**从不删除消息**；`main.main()` 里 `Ctrl+C` 用 `mark` 回滚整个 turn。
- 为什么重要：破坏一次，**之后每一个请求**都会失败，而且报错信息和真正的原因毫无关系。
- 怎么验证：`test_compaction_never_removes_or_reorders_messages`、`test_compaction_never_breaks_a_tool_result_out_of_its_pair`。

### 6. 渲染层不向外抛异常

`ui.py` 里每个对外函数都包在 `try/except: pass` 里，glyph 有 ASCII 回退。

- 在哪里：`ui.py` 整个文件（文件头注释就写着这条）。
- 为什么重要：终端里一个字符编码不出来、一个 Rich 面板画失败，不应该让你的对话结束。
- 怎么验证：**没有测试。** 这条靠约定守。改动 `ui.py` 时看到 `try/except: pass` 不要“清理”掉——那不是冗余。

---

## 4. 八个工具

| 工具 | 保证 | 会拒绝什么 |
|---|---|---|
| `read_file` | 大文件明确标 TRUNCATED | 二进制、>2MB、`.env` |
| `write_file` | 原子；创建父目录；跟随原文件换行风格 | `.env` |
| `edit_file` | 原子；**只换一处**；报告行号 | 0 处匹配、>1 处匹配、空 old_string、新旧相同 |
| `search_text` | 返回 `path:line:text`；跳过二进制和缓存目录 | 坏正则、工作区外的路径 |
| `list_files` | 返回工作区相对路径（`/` 分隔）；跳过缓存目录 | 工作区外的路径 |
| `web_search` | 走 DeepSeek 官方 search API | 空 query、>128 字符 |
| `fetch_url` | 返回标题 + Markdown 正文 | 非 http(s)、空 URL |
| `run_command` | 合并 stdout/stderr、报告 exit code、超时、输出上限 20k | 空命令、工作区外的 `cwd`。**不过滤命令内容。** |

`edit_file` 是改文件的正规方式。它只发送变化的那几行，而且在结构上就不可能丢掉模型没看到的部分。

**`search_text` 每次都会把匹配文件整个读进内存**（受 2MB 单文件上限保护）。几万文件的大仓库会明显变慢——见第 9 节。

---

## 5. 测试

```bash
uv run pytest        # 或 .venv\Scripts\python.exe -m pytest
```

84 个测试，约 1.3 秒，离线，不需要 key。

| 文件 | 守什么 |
|---|---|
| `test_tools.py` | 路径沙箱、原子写、截断提示、错误即文本、`.env` 对照 |
| `test_edit.py` | `edit_file` 的**每一种拒绝**、换行风格跟随、大文件定向编辑 |
| `test_search.py` | 检索结果格式、跳过密钥/缓存/二进制、结果上限、坏路径 |
| `test_context.py` | 压缩只动旧 tool 结果、绝不删消息、配对完整；流式工具调用分片重组 |
| `test_ui.py` | Markdown 流的安全切点（不切断代码块）、结果三态分类、单行摘要 |
| `test_loop.py` | 工具循环的消息配对顺序、并行多调用、请求失败后对话仍可用、轮次上限、循环内的压缩 |

`conftest.py` 的 `workspace` fixture 把 `tools.WORKSPACE_ROOT` 指向一个临时子目录（子目录，不是 `tmp_path` 本身——这样 `tmp_path` 就真的是“工作区外面”，逃逸测试才有地方可逃）。

### 没有覆盖的（诚实清单）

- **调真实 API 的端到端**。`stream_reply` 的 SSE 循环本身没测，只测了它的分片重组逻辑。`_run_tool_rounds` 有测试，但用的是一个假的 `stream_reply`。
- **`ui.py` 的 Live 区域**。终端的重绘行为没法在测试里断言，只能靠肉眼看。
- **`run_command`**。只测了不变量 #3 的间接路径，没测超时、编码回退这些。

---

## 6. 上下文预算

对话是只增不减的，所以有一个字符预算。超过就压缩。

| 常量（`main.py`） | 默认 | 含义 |
|---|---|---|
| `MAX_CONTEXT_CHARS` | 150,000 | 超过这个字符数开始压缩 |
| `KEEP_RECENT_TURNS` | 3 | 最近 3 个用户轮次**优先**不动 |
| `KEEP_RECENT_MESSAGES` | 12 | 最后 12 条消息**优先**不动 |
| `KEEP_NEWEST_RESULT` | 1 | **硬地板**：最新的那个 tool 结果是绝对不动 |
| `COMPACT_TOOL_CHARS` | 400 | 短于这个的 tool 结果不值得压缩 |

**怎么工作**：`_compact()` 把长于 400 字符的 `tool` 消息替换成「第一行 + `[elided: N characters ...]`」。其他一律不动，尤其**不删消息**（见不变量 #5）。

顺序是有讲究的，不是实现细节：

1. **保护区之外的结果先动，老的先动。**
2. **保护区之内的是最后手段**——只有把老的都削完了仍然超预算，才会碰它们。
3. **一旦回到预算之内就立刻停手**，不是能削多少削多少。
4. **最新的那个结果永不削。** 削掉它，模型就会去重跑同一个工具，然后陷入死循环。

第 2 条为什么必须存在：一个 turn 里读 40 个文件，光这一个 turn 就能把 12 条消息的窗口塞爆。如果窗口是“绝对不动”的墙，那恰好在最需要压缩的时候压缩器什么都不做。**所以窗口是偏好，不是墙。**

**你会看到**：压缩发生时有一行 `-- compacted N older tool results to stay inside the context budget`。

**局限（知道就好）**：

- 按字符算不等于按 token 算。中文大约 1 字符 ≈ 1 token，英文大约 4 字符 ≈ 1 token。所以 150,000 字符对中文内容可能已经接近上限。保守起见可以调小。
- 压缩只做“削短”，不总结、不成段、不做向量检索。够用，不聪明。
- 削短的只是**文本**。被削掉的内容不会以任何形式回来，除了模型自己重跑工具。
- 压完还在预算之上时不会继续压（继续压就是删消息了，违反 #5）。这时只能说：任务本身太大了。

---

## 7. 屏幕怎么读

工具结果那一行有三种状态：

| 符号 | 颜色 | 含义 |
|---|---|---|
| `✓` | 灰 | 成功 |
| `⚠` | 黄 | **成功了但不能完全信**——目前只有一种情况：读取被截断 |
| `✗` | 红 | 失败 |

其他行：

- `Assistant ▸` — 一轮回答开始，下面流式出现 Markdown。
- `✻ Thinking 2.4s` — 思考已完成并被折叠。改 `SHOW_THINKING = True` 可以看原始推理流。
- `⚙ edit_file  src/main.py  (12 -> 30 chars)` — 工具调用和它最值得看的那个参数。
- `-- 8.3s · 4 tool calls` — 本轮耗时和工具调用数。
- `-- compacted 6 older tool results ...` — 上下文被压缩了。
- `Assistant ▸ (no text this round)` — 模型这一轮只调工具，没说话。正常。

---

## 8. 这一轮改了什么

| 问题 | 严重性 | 修法 | 测试 |
|---|---|---|---|
| `write_file` 非原子，崩溃留半个文件 | 高 | `_atomic_write`：临时文件 + `os.replace` | `test_write_file_overwrites_atomically` |
| 截断的读取可以被原样写回，后半段永久丢失 | **最高** | 显眼 TRUNCATED + 新增 `edit_file` + UI 黄标 | `test_read_file_marks_truncation_loudly`、`test_edit_can_change_a_file_too_large_to_have_been_read` |
| Windows 上 `write_text` 把 `\n` 变成 `\r\n` | 中 | `newline=""` 写入 | `test_new_files_are_written_with_lf` |
| 编辑 CRLF 文件会重写整个文件的换行 → 单行改动显示成全文件 diff | 中 | `_newline_style` 检测 + `_match_newlines` 还原 | `test_editing_a_crlf_file_keeps_its_line_endings` |
| `write_file` / `edit_file` / `search_text` / `list_files` 的沙箱异常漏出去 | 中 | 统一 `try/except` → `Error:` 文本 | `test_no_file_tool_can_touch_a_secret` |
| 只能靠 `read_file` 一个个读来找代码 | 高 | 新增 `search_text`、`list_files` | `test_search.py` |
| `messages` 无限增长，迟早某次请求失败 | 高 | `_compact` 字符预算 | `test_context.py` |
| 压缩在“消息数少于保护期”时永远不动手，单个巨型 turn 完全不受控 | 高 | 保护区改成偏好而非硬墙；一次修完 | `test_one_huge_turn_is_compacted_within_the_turn` |
| `read_file` 会把二进制当文本灌进上下文 | 中 | 前 4KB 探 NUL，拒绝 | `test_read_file_reports_binary_instead_of_dumping_it` |
| 截断的读取在 UI 上显示成红色“失败” | 低 | 三态 `OK/WARN/BAD` | `test_verdict_warns_on_a_truncated_read_...` |
| 零测试 | 高 | 74 个 | — |

顺带修掉的两个我自己引入的 bug（测试抓到的）：`search_text` 里一个无用的 `found` 变量；`_match_newlines` 在 LF 文件里漏掉了对模型传来的 `\r\n` 的归一化。

**没有动的东西**：多 agent、会话持久化、`run_command` 过滤。理由见第 10 节。

---

## 9. 知道但故意没修

按风险排序。

### 1. `run_command` 完全不过滤（最高风险）

一句 `type .env` 就能拿到 API key。README 里有警告，但警告不是防线。

为什么没修：黑名单永远漏（`certutil -encode`、`Get-Content`、Python 单行……），白名单会把这个工具废掉。正确的做法是**对不可逆操作加确认**，而那是一个产品决策，需要你参与——见第 13 节第 1 条。

### 2. 会话完全在内存里

`exit` 之后一切消失。没有 `--continue`，没有历史文件（除了输入行本身存在 `~/.controller_history`）。

调试时有这个很难受：出问题的那次对话再也回不去。

### 3. `write_file` 仍然可以整文件覆盖

`edit_file` 的存在降低了它的使用频率，提示词也引导模型用它，但没有任何硬性拦截。

可以考虑的：如果目标文件已存在且新内容不到原文件 50%，返回一个警告（不阻止，但让模型和你都看见）。没做，因为合法的整体重写确实存在。

### 4. `search_text` 是朴素的

逐文件 `read_text` 全量读入再逐行正则。没有索引、没有并行、没有 `.gitignore` 感知（只有硬编码的 `SKIP_DIRS`）。几千文件没问题，几万文件会很慢。

### 5. 没有重试

API 一次 429 或一次网络抖动，就结束整个 turn。`_run_tool_rounds` 里的 `except Exception` 只打印一行然后返回。

### 6. token 估算按字符

见第 6 节的局限。精确计数需要按模型挂 tokenizer。

---

## 10. 决策记录

记下来是因为“为什么不做”比“做了什么”更容易忘。

**为什么不加多 agent。**
并行会把单 agent 的每个缺陷按 worker 数量放大。当前 `write_file` 是整文件覆盖、`run_command` 不过滤、没有会话隔离——6 个 worker 就是 6 份同时发生的数据丢失风险。而且 `ui.py` 是单写者设计（全局 `console`、`Live` 区域独占），并发输出的改造工作量大于 agent 逻辑本身。

如果要做，前提是：不变量 #1–#6 全部有测试守着，并且 worker 各自写 `git worktree`、合并是唯一写入口。

**为什么 `edit_file` 要求唯一匹配，而不是自动选第一个。**
选第一个是“猜”。猜错的后果是改动落进了另一个同名函数里，而且 diff 看起来完全正常。报错并告诉模型“匹配了 2 次，请多给点上下文”是**可自我修正**的失败。

**为什么工具失败返回文本而不是抛异常。**
模型拿到 `"Error: old_string appears 2 times"` 之后能立刻重试并成功。抛出异常则是整个 turn 死掉。区别不是风格，是能不能自愈。

**为什么用字符数而不是 token 数当预算。**
精确计数需要按模型挂 tokenizer，多一个依赖 + 多一个会过时的常量。字符数只要“大致对”就够用——它的任务不是省钱，是在请求失败之前先动手。

**为什么换行风格跟随原文件。**
一个 CRLF 文件里改一行，如果写回 LF，`git diff` 会显示整个文件都变了。那不是代码变更，那是噪音，而噪音会掩盖真正的变更。

**为什么保留 `write_file` 而不只留 `edit_file`。**
创建新文件、整体重写都需要它。而“只留 edit”会让模型为了新建文件去拼 `old_string`，那更糟。

---

## 11. 加一个工具：六个步骤

这是最常做的维护动作。顺序固定，漏一步就会出现“能用但难看”或“能用但不安全”。

1. **`tools.py` 写函数**。签名一律关键字参数（`run_tool` 用 `function(**arguments)` 调用）。开头 `_safe_path()`，所有失败返回 `f"{ERROR_PREFIX}..."`。
2. **`tools.py` 加 spec** 到 `TOOLS` 列表。`description` 是模型唯一的说明书，写清楚**什么时候该用**、**什么时候不该用**。
3. **`tools.py` 注册** `AVAILABLE_TOOLS`。
4. **`ui.py` 的 `_brief` 加分支**。不加的话终端上会显示一整坨 JSON。
5. **`ui.py` 的 `_verdict` 视情况加分支**。只有“成功但不能全信”的情况才需要 `WARN`。
6. **`tests/` 加测试**，至少包括：正常路径、`.env` 被拒、坏参数返回文本而不是抛异常。

**判据：加完之后不变量仍然是六条，才算好改动。** 如果新工具需要第七条不变量才能说清它保证什么，那它应该被拆小，或者你不该加它。

---

## 12. 你的闸门

一条规则，二值，不可欺骗：

> **任何一个改动，如果你不能一句话说出“这保证了什么”，就不合。**

说不出来 = 你只是看见了它，没读懂它。

补充三条：

- **看不懂 diff 的时候不要点头。** 让 agent 重做，或者让它只改更小的一块。点头的代价是几周后一个看不出因果的 bug。
- **测试变红就是停。** 不要“先合了再修”。这个项目的价值在于那六条不变量有探测能力，探测器响了还往前走，探测器就白建了。
- **`ui.py` 里的 `try/except: pass` 不是冗余。** 那是不变量 #6，不是可以清理的代码。

---

## 13. 下一步候选

按我建议的优先级。前两条是“不做会疼”，后面是“做了更好”。

### 1. 给 `run_command` 加确认闸门

不是黑名单。是：命令匹配一组不可逆模式（`rm`、`del`、`git push`、`> 文件`、`format`、`move`）时，在终端里显示命令并要求一个 `y`。

成本：`shell.py` 加约 40 行 + 一次 `ui.ask_confirm()`。
收益：把最高风险的那条从“靠警告”变成“靠机制”。

### 2. 会话持久化

最小版本：`--continue` 读 `~/.controller_sessions/last.json`，`messages` 直接反序列化。
成本：约 30 行。
收益：出问题的那次对话可以重放；这也是以后做多 agent 的前置。

### 3. 项目约定自动加载

启动时如果工作区有 `CONTROLLER.md`，把它的内容拼进 system prompt。
成本：约 10 行。
收益：agent 不用每次重新摸索“这个项目怎么跑测试”，你的重复解释少一大截。**性价比最高的一条。**

### 4. 检索提速

`search_text` 并行化，或者按 mtime 做一层缓存。等它真的变慢了再做。

### 5. 多 agent

条件是：不变量 #1–#6 有测试、会话能持久化、worker 走 `git worktree`。
在那之前做，是在并行化 bug。

---

## 14. 给下一个 agent 的交接

把下面这段直接贴进新会话：

> 这个项目是 `controller`，一个终端 agent。先读 `PROJECT.md`，特别是第 3 节的六条不变量和第 12 节的闸门规则。
>
> 改代码前先跑 `uv run pytest`（应该 84 passed）。改完再跑一次。
>
> 工具层：所有写操作必须经过 `tools._atomic_write`；所有失败返回 `Error:` 文本而不是抛异常；所有路径先过 `_safe_path`。加工具按 `PROJECT.md` 第 11 节的六步走，并在 `ui._brief` 里给它一个单行摘要。
>
> 渲染层：`ui.py` 里不要删 `try/except: pass`。
>
> 不要引入多 agent，不要给 `run_command` 加黑名单过滤，不要删消息来省上下文——这三件事的理由都写在 `PROJECT.md` 第 10 节。
>
> 回复用中文。
