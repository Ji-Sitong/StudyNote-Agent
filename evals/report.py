from math import ceil
from statistics import median


def render(rows, folder):
    text = [
        "# 离线回归对照",
        "",
        "合成数据，每种策略复用 60 条输入。检查状态、引用 ID 集合与指定文本片段。top1 只读一个检索结果，multi 最多读五个并优先覆盖不同资料类型。多来源场景按设计要求同时引用两份资料，因此 top1 无法通过这些用例。",
        "",
        "耗时为本地进程内运行，不含模型请求、数据库、网络或手机端开销。guard 为脚本注入工具异常。冲突用例仅验证展示差异与双方引用。此数据不评估语义答案质量、真实模型安全性或课堂表现。",
        "",
        "| 场景 | top1 | multi |",
        "|---|---:|---:|",
    ]
    for group in ("ask", "compare", "missing", "cards", "conflict", "guard", "全部"):
        scores = []
        for policy in ("top1", "multi"):
            xs = [
                x
                for x in rows
                if x["policy"] == policy and (group == "全部" or x["group"] == group)
            ]
            scores.append(f"{sum(r['ok'] for r in xs)}/{len(xs)}")
        text.append(f"| {group} | " + " | ".join(scores) + " |")
    for policy in ("top1", "multi"):
        xs = sorted(r["ms"] for r in rows if r["policy"] == policy)
        text.append(
            f"\n{policy} 的 P50 为 {median(xs):.3f} ms，P95 为 {xs[ceil(0.95 * len(xs)) - 1]:.3f} ms。"
        )
    content = "\n".join(text) + "\n"
    (folder / "REPORT.md").write_text(content, encoding="utf8")
    print(content)
