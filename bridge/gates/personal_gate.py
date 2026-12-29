"""Independent, non-rewriting manuscript checks. Reports contain locations, never excerpts."""
from collections import Counter
import re
import unicodedata

from bridge.privacy import ASSIGNMENT, is_sensitive
from scripts.check_public_hygiene import PATTERNS, norm

CITATION = re.compile(r"\[\s*(?:\d+(?:\s*[,;，；–—-]\s*\d+)*|@[\w.:/-]+)\s*\]")
NUMBER = re.compile(r"(?<!\d)(?:[+±−-][ \t]{0,3})?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
                    r"(?:[eE][+±−-]?\d+)?(?:[ \t]{0,3}[%％‰])?|(?<!\d)[+±−-]?\.\d+(?:[%％‰])?")
QUOTES = re.compile(r"""“[^”\n]{1,1600}”|‘[^’\n]{1,1600}’|「[^」\n]{1,1600}」|『[^』\n]{1,1600}』|"[^"\n]{1,1600}"|'[^'\n]{1,1600}'""")
HEADING = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]*)?(?:第[一二三四五六七八九十百千万0-9]+[章节篇部分条款项步]"
                     r"|[一二三四五六七八九十]+[、.]|[（(][一二三四五六七八九十0-9]+[）)]|\d+(?:\.\d+){0,5}[、.)）: ]?)")
LEAD = re.compile(r"(?:(?:已有|既有|相关|多项|部分)?研究|实验结果|分析结果|研究结果|结果|文献|分析|已有证据)"
                  r"(?:表明|显示|发现|指出|说明|证实|揭示)|据(?:已有)?研究(?:报道|可知)|"
                  r"\b(?:studies|findings|results|research)\s+(?:have\s+)?(?:show|indicate|suggest|reveal)(?:s|ed)?\b", re.I)
HARD = (
    ("slogan-verb", re.compile(r"赋能|助力|抓手|一举解决|彻底解决|全面赋能|打破壁垒|保驾护航"), "改用可核实的动作和对象。"),
    ("oral-transition", re.compile(r"其实|说到底|不难看出|换句话说|众所周知|毋庸置疑"), "删去口头过渡，保留有证据的关系。"),
    ("negative-positive-cliche", re.compile(r"(?:不是|并非|不在于)[^。！？!?；;\n]{0,48}(?:而是|而在于)"), "核对否定范围，直接陈述有依据的判断。"),
    ("mechanical-sequence", re.compile(r"(?:首先|其次|再次|最后|第一|第二|第三)[，、,：:]"), "用论证关系承接，保留必要的标题和步骤编号。"),
    ("formulaic-summary", re.compile(r"综上所述|总而言之|由此可见|值得注意的是|需要指出的是"), "删除无新增信息的总括，写清结论依据。"),
)
ACTION = re.compile(r"进行|开展|完成|实现|建立|提出|分析|比较|检验|评估|验证|说明|讨论|揭示|采用|使用|提高|降低|增加|减少|"
                    r"获得|得到|发现|显示|表明|构建|形成|提供|支持|解释|呈现|记录|报告|收集|整理|处理|计算|测量|观察|识别|"
                    r"确定|保留|剔除|纳入|排除|预测|检索|筛选|汇总|归纳|评述|考察|探讨|阐明|结合|推动|促进")
# Stop at clause punctuation so adjacent constructions are not swallowed into
# one match.  The short prefix exclusions keep common compounds such as
# “相对” and “针对” from being treated as the preposition “对”.
DUAL = re.compile(r"(?<![相针面反绝])对[^。！？!?；;，,\n]{1,24}?进行")
VAGUE = re.compile(r"其|它|该")
QUALIFIER = re.compile(r"尚未|尚无|并非|可能|也许|或许|预计|倾向于|可以|能够|应当|应该|必须|需要|一定|"
                       r"不能|无法|不得|不应|不低于|不高于|不超过|至少|至多|不足|大于|小于|高于|低于|优于|劣于|"
                       r"多于|少于|增加|减少|上升|下降|不|无|未|仅|除非|导致|相关|[<>!=]=|[<>≥≤≠=]|"
                       r"\b(?:may|might|could|cannot|must|should|can|never|not|only|unless|at least|at most)\b", re.I)
SENTENCES = re.compile(r".+?(?:[。！？!?；;]+|(?<!\d)\.(?=\s|$)|$)")
AI_CLAIM = re.compile(r"(?:a\s*i(?:gc)?|人工智能|机器生成)[\s\w]{0,18}(?:率|占比|得分|检测|score|detection|概率)"
                      r"[^\n。！？]{0,16}?\d+(?:\.\d+)?\s*[%％分]", re.I)


def visible(value):
    return sum(not c.isspace() for c in value)


def tokens(text):
    text = unicodedata.normalize("NFKC", text).replace("−", "-")
    refs = [re.sub(r"\s", "", m.group()) for m in CITATION.finditer(text)]
    values = [re.sub(r"[\s,]", "", m.group()) for m in NUMBER.finditer(CITATION.sub(" ", text))]
    return values, refs


def protected(text, source_quotes, terms):
    def quote(m):
        return " " * len(m.group()) if m.group()[1:-1].strip() in source_quotes else m.group()
    clean = QUOTES.sub(quote, text)
    for term in terms:
        clean = clean.replace(term, " " * len(term))
    return HEADING.sub(lambda m: " " * len(m.group()), clean)


def sentences(text):
    for paragraph, line in enumerate(text.splitlines(), 1):
        number = 0
        for match in SENTENCES.finditer(line):
            sentence = match.group()
            if sentence.isspace():
                continue
            number += 1
            yield f"第{paragraph}段第{number}句", sentence


def check(task, source, candidate, facts=None):
    rows, metrics = [], {"ai_tested": False, "ai_measured": False, "ai_rate": None, "ai_status": "UNTESTED"}
    counts = Counter()

    def add(level, code, message, location="全文"):
        # A repeated issue is counted globally, with the first eight locations exposed.
        counts[code] += 1
        if counts[code] <= 8:
            rows.append({"severity": level, "code": code, "message": message, "location": location})

    def report():
        status = "BLOCKED" if any(r["severity"] == "block" for r in rows) else (
            "WARN" if any(r["severity"] == "warn" for r in rows) else "PASS")
        return {"status": status, "findings": rows, "counts": dict(counts), "metrics": metrics}

    if not all(isinstance(v, str) and v.strip() for v in (task, source, candidate)):
        add("block", "invalid-input", "任务、原文与候选稿均不能为空。")
        return report()
    if max(len(source), len(candidate)) > 96000:
        add("block", "input-too-long", "请缩小正文范围后检查。")
        return report()
    facts = facts if isinstance(facts, dict) else {}
    for name, value in (("source", source), ("candidate", candidate)):
        try:
            if is_sensitive(value):
                add("block", "sensitive-" + name, "请移除可能识别个人或机构的内容。")
            if ASSIGNMENT.search(norm(value)) or PATTERNS["secret"].search(norm(value)):
                add("block", "credential-" + name, "疑似包含凭据，请先移除。")
        except Exception:
            add("block", "privacy-check-error", "未能完成脱敏检查。")
    if rows:
        return report()

    n, m = visible(source), visible(candidate)
    paired = facts.get("same_scope", True) and facts.get("paired", True)
    ratio = m / n if n and paired else None
    metrics.update(source_chars=n, candidate_chars=m, length_ratio=ratio,
                   length_ratio_measured=ratio is not None, paired_scope=bool(paired),
                   length_soft_pass=None if ratio is None else 95 * n <= 100 * m <= 105 * n)
    if metrics["length_soft_pass"] is False:
        add("warn", "length-soft-range", "去空白字数比超出 95%–105%。优先保全事实，勿机械增删。")
    if (AI_CLAIM.search(candidate) or PATTERNS["score-bound"].search(norm(candidate))
            or PATTERNS["score-target"].search(norm(candidate))):
        add("block", "ai-unverified-rate", "没有绑定本版的检测报告，不能陈述检测率。")

    old, refs = tokens(source)
    new, citations = tokens(candidate)
    for name, before, after in (("number", old, new), ("citation", refs, citations)):
        metrics[name + "_count_source"] = len(before)
        metrics[name + "_count_candidate"] = len(after)
        metrics[name + "_missing_count"] = sum((Counter(before) - Counter(after)).values())
        metrics[name + "_extra_count"] = sum((Counter(after) - Counter(before)).values())
    if Counter(old) != Counter(new):
        add("block", "numeric-drift", "数字、正负号或百分比改变，请逐项核对对象、单位、时段与分母。")
    elif old != new:
        add("block", "numeric-order-drift", "数字次序改变，请核对各数值与对象的对应关系。")
    if refs != citations:
        add("block", "citation-drift", "引文编号、数量或顺序改变，请核对原文和引文归属。")

    requested = facts.get("terms") or []
    terms = [v for v in requested if isinstance(v, str) and 2 <= len(v) <= 24
             and v.strip() == v and not re.search(r"[\n。；！？!?，,：:]", v) and v in source and v in candidate]
    metrics.update(formal_terms_accepted=len(terms), formal_terms_rejected=len(requested) - len(terms))
    if metrics["formal_terms_rejected"]:
        add("warn", "term-unverified", "有术语未在两稿中完整出现或含句段标点，未予豁免。")
    direct = {match.group()[1:-1].strip() for match in QUOTES.finditer(source)}
    previous = protected(source, direct, terms)
    current = protected(candidate, direct, terms)
    old_sentences = list(sentences(previous))
    current_sentences = list(sentences(current))
    raw_sentences = list(sentences(candidate))
    metrics["paragraphs"] = [len([p for p in text.splitlines() if p.strip()]) for text in (source, candidate)]
    metrics["sentences"] = [len(old_sentences), len(current_sentences)]
    if metrics["paragraphs"][0] > metrics["paragraphs"][1] or len(old_sentences) > len(current_sentences):
        add("warn", "coverage", "段落或句子减少，请核对合并处是否遗漏证据、条件或结论。")
    for location, sentence in raw_sentences:
        size = visible(sentence.rstrip("。！？!?；;."))
        if size < 8 and len(raw_sentences) > 1 and not HEADING.match(sentence):
            add("warn", "isolated-short-sentence", "短句可能落单，请检查与相邻论证的衔接。", location)
        if size >= 100:
            add("warn", "overloaded-sentence", "长句承载信息较多，宜在证据或条件转换处拆分。", location)

    def profile(sentence):
        return [value.casefold() for value in QUALIFIER.findall(sentence)]

    # Count within the very same sentence spans used for locating findings.
    dui_per_sentence = [len(DUAL.findall(sentence)) for _, sentence in current_sentences]
    dui_count, vague_count = sum(dui_per_sentence), len(VAGUE.findall(current))
    metrics.update(dui_jinxing_count=dui_count, vague_pronoun_count=vague_count)
    for i, (location, sentence) in enumerate(current_sentences):
        for code, pattern, suggestion in HARD:
            if pattern.search(sentence):
                add("block", code, suggestion, location)
        if sentence.count("的") >= 3:
            add("warn", "modifier-chain", "修饰链较长，请先找中心词，再拆分条件。", location)
        if len(ACTION.findall(sentence)) >= 3 and "了" in sentence:
            add("warn", "dense-verb-object", "动作密集，请核对动词与对象，删去多余的完成体标记。", location)
        if dui_count >= 2 and dui_per_sentence[i]:
            add("warn", "repeated-dui-jinxing", "多次使用“对……进行……”，可让动词直接带宾语。", location)
        if vague_count >= 3 and (100 * vague_count >= m or vague_count >= 5) and VAGUE.search(sentence):
            add("warn", "vague-reference-density", "代称集中，请核对“其、它、该”具体所指。", location)
        was = old_sentences[i][1] if i < len(old_sentences) else ""
        if profile(was) != profile(sentence):
            add("warn", "qualification-drift", "请逐句回查情态、否定、因果、比较符和限定强度。", location)
    if any(profile(sentence) for _, sentence in old_sentences[len(current_sentences):]):
        add("warn", "qualification-drift", "原文末段含限定，核对改后对应句。", old_sentences[len(current_sentences)][0])

    review = task == "2.3" or facts.get("literature_review") is True or facts.get("section") == "related-work"
    maximum = 0
    if review:
        for index, paragraph in enumerate(current.splitlines(), 1):
            amount = len(LEAD.findall(paragraph))
            maximum = max(maximum, amount)
            if amount > 1:
                add("block", "literature-lead-in-density", "本段结果总结引导语超过一次，请合并同类结果。", f"第{index}段")
    metrics.update(literature_review=review, literature_lead_in_max=maximum)
    metrics["manual_review"] = {"facts": "manual", "statistics": "manual", "graphics": "manual"}
    add("manual", "manual-facts", "逐项确认事实、冲突定值、引文实读及文献支持范围。")
    add("manual", "manual-statistics", "核查统计假设、可比性、公式等价、单位、分母和原始表格。")
    add("manual", "manual-graphics", "核对原图、坐标、灰度与打印清晰度。没有原图时标为待确认。")
    add("manual", "ai-unmeasured", "AI 检测未测。请人工判断语体、误报及豁免依据。")
    if task.startswith(("7.", "8.", "9.", "10.")):
        add("manual", "manual-declarations", "核实匿名、伦理、数据共享、作者声明与对外沟通授权。")
    return report()
