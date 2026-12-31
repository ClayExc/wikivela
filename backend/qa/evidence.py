"""本地摘录的保守证据检查。区分查到主题与查到具体所问属性。"""
import re

from backend.qa.query_understanding import QueryFeatures

_STOP = set("a an the what where when how which who does do is are can will should would "
            "was were to at be on for from in by of and or with i it many first".split())
_GENERIC = {"内容", "信息", "方式", "格式", "方法", "步骤", "流程", "操作", "问题", "要求", "事项", "项目", "版本", "情况"}


def _english_terms(text):
    return {word: re.sub(r"(?<=\w{3})(?:ied|ed|ing|es|s)$", "", word)
            for word in re.findall("[a-z]+", text.casefold()) if word not in _STOP}


def missing_attribute(features: QueryFeatures, passages: list[str]) -> list[str]:
    """仅对明确的属性问题加门槛。证据可来自同一资料的不同段落。"""
    q = features.original_query.strip()
    if features.inherited_from_history or features.numeric_value is not None:
        return []
    if q.isascii():
        terms = _english_terms(q)
        if len(terms) >= 2:
            missing = min(([word for word, stem in terms.items() if stem not in stems]
                           for stems in (set(_english_terms(p).values()) for p in passages)), key=len)
            if len(missing) * 2 > len(terms):
                return missing
        return []
    if not re.search(r"多少|几[号时年月天小]|多长|什么|哪个|怎么算|哪里|多大|多高|多远", q):
        return []
    # 复合比较不应因为各段分别只覆盖一个主题而被拦截。
    if re.search("分别|对比|哪些|各自|区别", q):
        return []
    import jieba.posseg
    nouns = [w for w, tag in jieba.posseg.cut(q) if tag.startswith("n") and len(w) > 1]
    if not nouns:
        return []
    # 数量、时长、规格等问题要求同一段同时涉及对象与量值，避免从另一篇借用数字。
    if re.search(r"多少|几号|几小时|多长|多大|多高|多远", q):
        topics = [w for w in features.distinctive_terms if w not in _GENERIC and not w.startswith(("几","多"))]
        if topics:
            relevant = [p for p in passages if topics[0].casefold() in p.casefold()
                        and (len(topics) < 3 or any(w.casefold() in p.casefold() for w in topics[1:]))]
            quantity = r"\d|[零一二三四五六七八九十百千万两]+(?:个|[年月日天时分秒米元号倍]|小时|像素|毫米)|不限|不限制|无限|免费|无上限|永久|半[天月年]"
            if re.search("几小时|几分钟|几秒", q):
                quantity = r"小时|分钟|秒|天|钟头|不限|永久"
            if not any(re.search(quantity, p) for p in relevant):
                return [topics[0]+"的具体数值"]
    target = nouns[-1]
    if target in _GENERIC or target.startswith(("多", "几")):
        return []
    if not re.search(re.escape(target) + r"(?:是|有|叫|怎么|多少|[？?]|$)", q):
        return []
    if not any(target in p for p in passages):
        return [target]
    return []
