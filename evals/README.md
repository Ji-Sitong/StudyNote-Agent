# AgentEval · 学习智能体策略评测

从仓库根目录运行。评测工具可以先单独检查历史数据，也可以调用同一仓库的学习助手重新跑实验。

## 配对复盘

~~~sh
python -m evals.compare
python -m evals.compare --split dev
python -m evals.compare --candidate evals/results/study/planned-all-2ed50d8f.json
~~~

默认对照是原生成流程与首次证据选择流程。最后一行是针对已知错误修改后的同题回归。详见[实验报告](../docs/STUDY_REPORT.md)。

1. 每组实验的题目与资料以 SHA-256 指纹关联。脚本检查指纹、题号、分组与标签是否一致。
2. 对问答、查漏和复习卡分别检查状态、引用集合与关键词，缺失题必须追问并且不带引用。历史日志只保留命中标记，不保存回答原文。
3. 配对统计改善、持平和退步，按照首次检索结果和实际引用标记待排查环节。自动标记只说明失败现象，根因还需要结合资料人工核对。

| 案例 | 首次现象 | 建议验证的改动 |
|---|---|---|
| lesson-04-paraphrase | 已检索到容量规则，选中例题中的数组长度 | 将规则型问法与数值型问法做成对照，检验资料类型和问题意图的联合排序 |
| lesson-04-review | 制卡引用了其他章节 | 针对关键词弱匹配增加章节相关性校验 |
| lesson-05-absent | 同主题材料被当作报告页数的证据 | 检查证据是否包含用户要求的数量和单位 |
| lesson-07-paraphrase | 选中简略笔记，遗漏先进先出条件 | 比较简略笔记和讲义的答案覆盖度 |
| lesson-09-absent | 将例题数字当成成绩占比的依据 | 未找到百分比依据时追问 |

## 运行实验

先安装仓库根目录的 requirements.txt。默认不向外部服务发送数据。模型实验只接受本机回环地址。下方示例假定已经启动支持 JSON Schema 的对话服务以及向量服务，别名要与实际服务一致。

~~~sh
export MODEL_BASE=http://127.0.0.1:18181/v1
export MODEL=qwen3
export EMBEDDING_BASE=http://127.0.0.1:18182/v1
export EMBEDDING_MODEL=qwen3-embedding
export LLAMA_JSON=1
python -m evals.study --strategy lexical --split all
python -m evals.study --strategy generative --split all
python -m evals.study --strategy planned --split all
~~~

运行结果默认保存在 .local/study。配对比较时用 --base 和 --candidate 指定两个 JSON 文件。可选 --publish 把合成题和评分写入自己配置的本机 Langfuse，需另设 LANGFUSE_BASE_URL、LANGFUSE_PUBLIC_KEY 和 LANGFUSE_SECRET_KEY。不要提交密钥。

主实验包含 10 组材料的 60 道题。另一个命令 python -m evals.benchmark 用于工具异常、权限和固定策略的离线回归，样例与主实验分开统计。
