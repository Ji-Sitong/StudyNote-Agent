# 学习工作台 · Agent Core 0.4

面向课堂复习的 Python 服务与浏览器界面。可以选择手写笔记转出的文字、讲义或字幕，核对引用，找出可能遗漏的条件，生成待确认的复习卡。独立服务及演示采用 MIT 许可证。

## 快速体验

Windows 使用 Python 3.11，在工程根目录执行以下命令。演示页使用本地服务，不读取账户、历史笔记或任何模型密钥。

~~~powershell
.\scripts\setup.ps1
.\scripts\start.ps1
~~~

浏览器打开 http://127.0.0.1:8765/demo/ 。默认是一份物理课堂示例。点“开始查漏”，再点结果中的“课堂讲义”定位原文。切换到算法示例，取消勾选讲义后观察引用如何改变。体验模式采用关键词检索和摘录，最多五段合计六千字。刷新页面会丢弃未保存的编辑。

其他平台可在虚拟环境执行以下命令。访问码请在服务启动前通过环境变量设置，至少 16 个随机 ASCII 字符。不要填写在源码、截图或提交记录里。

~~~sh
python -m pip install -r requirements.txt
python -m uvicorn services.agent.api:create_app --factory --host 127.0.0.1 --port 8765 --no-access-log
~~~

## 个人模式

选择右上角“体验模式”，输入该服务的 AGENT_TOKENS 中的单个访问码。访问码只保存在页面内存。连接后请求会按服务端模型配置发送选中内容。只使用获准的资料。个人模式的复习卡会先在服务端建立待确认草稿，用户确认后才能进入保存列表。关闭页面不会清除服务端草稿。停止等待仅中止浏览器请求，已发出的模型请求可能继续执行。

| 能力 | 配置与限制 |
|---|---|
| 无模型 | 不设置 MODEL 和 EMBEDDING_MODEL，使用 BM25 和摘录 |
| 本机模型 | 配置 MODEL、MODEL_BASE、EMBEDDING_MODEL、EMBEDDING_BASE。使用支持 JSON Schema 的本地 llama.cpp 时设置 LLAMA_JSON=1、LOCAL_PLANNER=1。本次评测使用 Qwen3 与 Qwen3 Embedding |
| 模型选证据 | 先检索和阅读，再由模型选择来源、重查或追问。重查仅一次，只接受原问题内的连续词。答案摘自源文本，句子相关性、来源范围及引用仍需人工核对 |
| 通用模型 | LLAMA_JSON=0 时使用兼容接口的结构化动作循环。云端必须使用 HTTPS，API 密钥只放服务器。尚未验证付费端点 |
| 数据库 | 默认 SQLite。配置 DATABASE_URL 可使用 PostgreSQL。默认 Python 余弦检索。VECTOR_BACKEND=pgvector 需要先在对应数据库中启用 vector 扩展，首次启动将给 kb_fragments 添加存储型生成列。已有数据库先备份。限定账号和资料版本后进行精确余弦计算，未使用近似索引 |
| 可观测性 | 默认关闭。使用自己的本地 Langfuse 配置 TRACE_ENABLED=1 与 TRACE_TRANSPORT=ingestion。记录步骤、命中数和前一事件至当前事件的时间间隔，不传问题正文和原文 |

Compose 在首次初始化的空数据卷里运行 scripts/pgvector.sql。已有数据卷需由数据库所有者先启用扩展。按 .env.example 配置随机字母数字组成的 POSTGRES_PASSWORD 和 AGENT_TOKENS 后运行 docker compose up --build。容器里的回环地址指向容器自身。当前未实测 Docker。个人服务仅限本机，不建议放到公网。

## 可恢复的复习任务

在 http://127.0.0.1:8765/docs 查看请求结构和身份校验要求。计划与偏好通过 API 使用。网页提供单次任务。示例中的资料名需先通过知识库接口收录。

1. 通过 PUT /v1/knowledge/{book} 收录资料。更新要提交当前 prior 版本。
2. 可选 PUT /v1/preferences 提交 `{"modes":["compare","cards"],"confirm":true}`。GET 查看，DELETE 删除。只记动作顺序。选择 preference 才会使用，已创建的计划保留原顺序。
3. POST /v1/plans 需要显式同意保存问题、资料版本与步骤记录。auto 优先执行明确给出的任务，模糊需求可由本机模型选组合。manual 允许指定 modes。输入示例如下。

~~~json
{"query":"牛顿第二定律适用条件，先解释再查漏最后制作复习卡","books":["demo-lecture","demo-notes","demo-caption"],"remember":true,"route":"auto"}
~~~

4. POST /v1/plans/{id}/next 提交 `{"version":0}`，后续使用最新返回的 plan.version。每次执行一步。下一步优先使用上一步引用中仍进入检索前五名的资料。断线后 GET /v1/plans/{id} 查看进度，运行租约为 90 秒。任务失败不推进，资料版本变化需新建计划。检查点只保存结果标识、状态和引用，不保留回答副本，故无法重取之前的回答。计划中的卡片仅返回预览。如需持久化卡片，另用 /v1/runs?keep_draft=true 并确认。
5. DELETE /v1/plans/{id} 删除计划，独立收录的资料需另行删除。删除资料也不会代替删除计划内的问题。

## 工具与评测

MCP 通过 `python -m services.agent.mcp_server --input examples/physics.json` 启动，包含搜索笔记、读取来源、按时间筛选字幕和对比或预览卡片四项只读工具。文件由宿主指定。

~~~sh
python -m pytest -q tests
python -m evals.benchmark
~~~

此处 benchmark 为服务内部的故障注入及工具回归。60 道课堂合成题和诊断报告已移至 [AgentEval](https://github.com/Ji-Sitong/AgentEval)。从 AgentEval 根目录执行 `python -m evals.live` 连接本仓库，默认只用本机 /demo/run。模型实验的预计算、开关及限制见[本地适配器](https://github.com/Ji-Sitong/AgentEval/tree/main/evals)。

## 0.4 执行证据

单次任务返回 first_retrieval 字段，最多五个首轮来源 ID。最终 citations 可包含关键词重查后的来源，两者可能不同。网页展开执行记录可以同时看到这两组材料。体验模式也遵守用户指定的来源和日期等缺失信息限制，但仍是词法摘录，不会调用推理服务。

在个人模式启用本地规划后，检查问题是在问规则还是问例题。首位讲义能提供明确的顺序或条件关系、候选仅有简略笔记或例题时，引入条件式校正。用户指定资料类型、例题或具体数值时不应用这条规则。另有针对单一来源的主题核对。若重查得到相同的有序片段列表，返回 needs_input。上述启发式规则在表达含糊或多处数字并存时仍可能失败。
