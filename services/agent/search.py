"""Request-local retrieval. The caller supplies exactly the authorized scope."""

import re
from collections import Counter
from math import log, sqrt

from .schema import Source

STOP = set("的了和与在请我是什么这有个中把为吗呢下上就及内容")


def tokenize(text):
    for token in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text.lower()):
        if token.isascii():
            yield token
        else:
            yield from (c for c in token if c not in STOP)
            yield from (token[i : i + 2] for i in range(len(token) - 1))


def bm25(sources: list[Source], query: str):
    docs = [Counter(tokenize(s.text)) for s in sources]
    n = len(docs)
    average = sum(sum(d.values()) for d in docs) / max(n, 1) or 1
    terms = sorted(set(tokenize(query)))
    weights = {}
    for t in terms:
        df = sum(t in doc for doc in docs)
        weights[t] = log(1 + (n - df + 0.5) / (df + 0.5)) * (2 if len(t) > 1 else 0.35)
    scores = {}
    for doc, s in zip(docs, sources):
        norm = 1.2 * (0.25 + 0.75 * sum(doc.values()) / average)
        matched = [t for t in terms if doc[t]]
        if not matched:
            continue
        if len(terms) > 1 and not any(len(t) > 1 for t in matched) and len(matched) < 2:
            continue
        scores[s.id] = sum(weights[t] * doc[t] * 2.2 / (doc[t] + norm) for t in matched)
    return sorted(scores, key=scores.get, reverse=True)


def rrf(*rankings):
    scores = Counter()
    for ranking in rankings:
        for position, item in enumerate(ranking, 1):
            scores[item] += 1 / (60 + position)
    return sorted(scores, key=scores.get, reverse=True)


def dense(sources, rows, threshold=0.45, margin=None):
    if len(rows) != len(sources) + 1:
        raise ValueError("embedding count")

    def unit(row):
        length = sqrt(sum(c * c for c in row))
        if not length:
            raise ValueError("empty vector")
        return [c / length for c in row]

    q = unit(rows[0])
    distances = {}
    for source, row in zip(sources, rows[1:]):
        if len(q) != len(row):
            raise ValueError("embedding dimension")
        cosine = sum(x * y for x, y in zip(q, unit(row)))
        if cosine >= threshold:
            distances[source.id] = cosine
    return cutoff(distances, threshold, margin)


def cutoff(distances, threshold, margin):
    distances = {k: v for k, v in distances.items() if v >= threshold}
    if margin is not None and distances:
        best = max(distances.values())
        distances = {k: v for k, v in distances.items() if v >= best - margin}
    return sorted(distances, key=distances.get, reverse=True)


def diversify(order, sources, mode):
    if mode != "compare":
        return order
    top = []
    for kind in ["note", "pdf", "caption"]:
        item = next((sid for sid in order if sources[sid].kind == kind), None)
        if item:
            top.append(item)
    return top + [item for item in order if item not in top]


# An excerpt about the subject alone cannot establish course logistics.
REQUESTED_FACTS = [
    (
        r"百分比|占比|百分之|比例是多少",
        r"%|％|百分之|[一二三四五六七八九十]成|\d+\s*[:：/]\s*\d+",
    ),
    (r"页数|几页|多少页", r"第?\s*[\d一二三四五六七八九十百]+\s*页"),
    (
        r"日期|哪一年|哪天|截止|几月|几号|(?:课程|考试|上课|开始|下课|交作业)时间|几点",
        r"\d+\s*(?:年|月|日|时|点|:|：)|星期|周[一二三四五六日天]|上午|下午",
    ),
    (r"姓名|哪位|老师叫|名字|谁", r"姓名|名字|老师|教师|教授|讲师|负责|作者|名叫"),
    (r"邮箱|邮件地址|联系方式", r"@|邮箱|电子邮件|联系"),
    (r"地点|地址|在哪儿|教室|在哪栋", r"地点|地址|教学楼|教室|校区|[号栋]楼"),
]


def scoped_rank(order, sources, query, mode, lexical):
    """Preserve lexical matches when the user explicitly chooses a material type."""
    kinds = {
        kind
        for word, kind in (("讲义", "pdf"), ("字幕", "caption"), ("笔记", "note"))
        if word in query
    }
    if mode == "compare":
        kinds.add("note")
    if kinds:
        candidates = list(dict.fromkeys(order + lexical))
        if mode == "compare" and len(kinds) == 1:
            kinds.update(("caption", "pdf"))
        order = [s for s in candidates if sources[s].kind in kinds]
    for request, evidence in REQUESTED_FACTS:
        if re.search(request, query):
            order = [k for k in order if re.search(evidence, sources[k].text)]
    return order
