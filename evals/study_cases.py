"""Synthetic lessons written for retrieval evaluation, split by topic."""

from dataclasses import dataclass

from services.agent.schema import Source, Task

# Topic, note, fuller statement, detail, caption example, value, paraphrase, unavailable fact.
LESSONS = [
    (
        "二分查找",
        "每次排除一半区间",
        "二分查找要求待查序列有序",
        "有序",
        "二分查找练习的目标值为 47，记录区间左右边界",
        "47",
        "折半搜索前对数据有什么要求",
        "发明人出生在哪一年",
    ),
    (
        "牛顿第二定律",
        "合外力等于质量乘以加速度",
        "牛顿第二定律的简化表达式要求在惯性参考系中且质量恒定",
        "质量恒定",
        "牛顿第二定律小车实验中测得合外力为 18 牛",
        "18",
        "使用合外力公式时对物体质量有什么限制",
        "作业提交日期",
    ),
    (
        "数据库事务",
        "多个操作作为整体执行",
        "数据库事务的原子性要求操作全部完成或全部撤销",
        "全部撤销",
        "数据库事务转账练习中转出金额为 73 元",
        "73",
        "一组转账操作中途失败应如何处理",
        "任课教师姓名",
    ),
    (
        "循环队列",
        "头尾指针循环移动",
        "循环队列在预留一个空位时的可用容量为数组长度减一",
        "长度减一",
        "循环队列上机题给出的数组长度为 29",
        "29",
        "环形缓冲区牺牲一个位置后可以放几个元素",
        "考试教室门牌号",
    ),
    (
        "进程死锁",
        "进程之间相互等待",
        "进程死锁的必要条件之一是循环等待",
        "循环等待",
        "进程死锁资源分配图例题中有 16 个进程",
        "16",
        "多个进程形成资源等待环涉及什么条件",
        "实验报告页数",
    ),
    (
        "虚拟内存",
        "虚拟地址映射到物理地址",
        "虚拟内存采用请求分页时，访问尚未调入的合法页会触发缺页异常",
        "缺页异常",
        "虚拟内存换页练习共发生 12 次磁盘读取",
        "12",
        "访问尚未装入内存的合法页面有什么后果",
        "答辩开始时间",
    ),
    (
        "广度优先搜索",
        "逐层访问结点",
        "广度优先搜索通常通过先进先出的队列维护待访问结点",
        "先进先出",
        "广度优先搜索示例图共有 24 个顶点",
        "24",
        "按层遍历时等待访问的节点应按什么次序处理",
        "授课老师的邮箱",
    ),
    (
        "归并排序",
        "将排好序的子序列合并",
        "归并排序要保持稳定性，两个元素相等时应先取左侧元素",
        "左侧元素",
        "归并排序的实验输入由 65 个记录组成",
        "65",
        "左右有序表键值相同时如何维持原来的相对顺序",
        "下次课在哪栋楼",
    ),
    (
        "最短路径",
        "寻找代价最小的路线",
        "最短路径算法 Dijkstra 的标准实现要求所有边权非负",
        "非负",
        "最短路径练习从起点到终点的总代价为 31",
        "31",
        "使用迪杰斯特拉算法时边的权值必须满足什么条件",
        "作业所占成绩百分比",
    ),
    (
        "线程同步",
        "控制多个线程访问共享数据",
        "线程同步中的互斥锁要求同一时刻至多一个线程持有该锁",
        "至多一个",
        "线程同步实验中的计数器起始值为 86",
        "86",
        "同时能有几个线程拿到同一把互斥锁",
        "实验课的具体日期",
    ),
]


@dataclass
class Case:
    key: str
    split: str
    category: str
    task: Task
    expected: set[str]
    term: str


def cases():
    for i, (topic, note, detail, term, example, value, question, missing) in enumerate(
        LESSONS
    ):
        split = "dev" if i < 3 else "holdout"
        other = LESSONS[(i + 1) % 3 if i < 3 else 3 + (i - 2) % 7][2]
        texts = [
            ("note", f"{topic}：{note}。"),
            ("pdf", f"{detail}。"),
            ("caption", example + "。"),
            ("pdf", other + "。"),
        ]
        docs = [
            Source(
                id=key,
                kind=kind,
                text=text,
                page=f"P{j + 1}",
                seconds=35 if j == 2 else None,
            )
            for j, (key, (kind, text)) in enumerate(zip("npct", texts, strict=True))
        ]
        for category, mode, query, required, word in [
            ("direct", "ask", f"讲义里关于{topic}的要点是什么？", "p", term),
            ("paraphrase", "ask", question + "？", "p", term),
            ("time", "ask", f"{topic}的例子中，字幕给出了哪个数值？", "c", value),
            ("gap", "compare", f"对照讲义，我的{topic}笔记漏掉了什么？", "np", term),
            ("review", "cards", f"就{topic}的讲义内容生成一张复习卡。", "p", term),
            ("absent", "ask", f"{topic}这节课的{missing}？", "", ""),
        ]:
            yield Case(
                f"lesson-{i + 1:02}-{category}",
                split,
                category,
                Task(query=query, mode=mode, sources=docs),
                set(required),
                word,
            )
