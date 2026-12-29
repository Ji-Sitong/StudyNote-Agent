# StudyNote Agent

面向大学生复习的学习助手。把笔记、讲义和课堂字幕放在一起，查找漏掉的前提，沿引用核对原文，再生成待确认的复习卡。此仓库提供可在本机运行的 Python 服务、独立网页和四项只读 MCP 工具。评测平台单独维护在 [AgentEval](https://github.com/Ji-Sitong/AgentEval)。

[执行循环](services/agent/runtime.py) · [计划与恢复](services/agent/plans.py) · [检索](services/agent/search.py) · [证据选择](services/agent/planner.py) · [安装、接口与参数](docs/CORE.md)

## 跑一次课堂查漏

使用 Python 3.11，在仓库根目录创建虚拟环境。

~~~sh
python -m venv .venv
~~~

Windows PowerShell 用 `.\.venv\Scripts\Activate.ps1`，macOS 或 Linux 用 `source .venv/bin/activate` 激活后运行以下命令。

~~~sh
python -m pip install -r requirements.txt
python -m services.agent
~~~

打开 [学习工作台](http://127.0.0.1:8765/demo/)。无需登录即可试用，默认通过关键词检索和原文摘录完成，不调用付费服务。

1. 保留示例中的笔记、讲义和字幕，点“开始查漏”。点击引用回到原文，检查合外力公式省略的前提。
2. 切到“问资料”，输入“牛顿第二定律讲义中有没有课程考试日期？”。资料中没有日期，页面应提示补充信息。
3. 展开“查看执行记录”。首轮检索列出最多 5 个片段的来源，最终引用仅列出用于回答的来源。切换至“复习卡”，在体验模式中可预览，个人服务下需要确认才能保存。
4. 如需大模型推理、向量检索或跨步骤记忆，按[配置说明](docs/CORE.md)启用个人模式。示例只处理已转成文字的资料，不含移动端、课堂原文件、模型权重或个人数据。

## 为什么命中讲义后仍会答错

课堂例题给出“数组长度为 29”，而问题问的是循环队列预留一个位置后的通用容量。首次实验召回了正确讲义，模型最后选了例题。0.4 在原有检索顺序中检查问题是在问通用条件还是例题数值，明确指定的材料和数值优先。若改写检索词后读到完全相同的有序片段列表，则提示补充材料。规则未覆盖所有自然语言表达。

| 环节 | 设计与限制 |
|---|---|
| 理解与规划 | 按顺序执行明确请求，处理“不要制卡”等排除条件。模糊请求可用本机模型从 7 种组合中选择 |
| 检索与复用 | BM25 和向量排序用 RRF 融合。上一步引用只有仍在本轮前五名内才会再次参与排序 |
| 执行与核对 | 本地规划模式按结构化动作选择材料、重查或追问。核对引用范围、摘录和数字，最多重查一次 |
| 持久化 | SQLite 或 PostgreSQL 保存偏好与任务检查点，使用版本和租约控制并发恢复。pgvector 可选 |
| 追踪 | 默认关闭外部追踪。可启用本机 Langfuse，按步骤记录命中数、耗时、回退与用量 |

## 验证

~~~sh
python -m pytest -q tests
python -m evals.benchmark
~~~

上述 benchmark 仅验证内部工具与防护行为。要复核首次 42 道合成保留题的 19/42 与 37/42 对照，请在 [AgentEval](https://github.com/Ji-Sitong/AgentEval) 根目录运行 `python -m evals`。启动本仓库后，可从 AgentEval 执行 `python -m evals.live` 发起 60 次离线 HTTP 请求，或使用 `python -m evals.probes` 测试 12 道独立诊断题。不同模型、策略和计时口径不可混用，详见[实验报告](https://github.com/Ji-Sitong/AgentEval/blob/main/docs/STUDY_REPORT.md)。

学习助手只面向本机。请核实自定义模型服务的数据处理与计费方式。自有代码使用 [MIT 许可证](LICENSE)，第三方组件遵循各自许可。
