"""Read the upstream literal declarations without evaluating upstream scripts."""
import json
import re
from check_public_hygiene import ROOT, Blocked, digest, read_bytes, unique_pairs

BUILDER = "docs/builder/"
SOURCE_FILES = ("LICENSE", BUILDER + "index.html", BUILDER + "examples/chapters.json",
                BUILDER + "examples/evidence.json")
LANGS = ("zh", "en")
PRESETS = ("general", "journal", "thesis", "review")
IDS = [f"{ch}.{n}" for ch, size in enumerate((2, 3, 5, 3, 8, 7, 5, 4, 3, 3), 1)
       for n in range(1, size + 1)]
LOGIC = (("extractPlaceholders", "renderChrome"), ("updatePreview", "loadSample"),
         ("loadSample", "writeClipboard"), ("insertImportedText", None))


def dumps(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def json_data(text):
    return json.loads(text, object_pairs_hook=unique_pairs)


def literal(html, name):
    start = re.search(r"^    const " + re.escape(name) + r" = ", html, re.M)
    if not start:
        raise Blocked("declaration-" + name)
    text = html[start.end():]
    if name == "PROMPT_DATA":
        value, end = json.JSONDecoder(object_pairs_hook=unique_pairs).raw_decode(text)
        if not text[end:].startswith(";"):
            raise Blocked("prompt-literal")
        return value
    end = re.search(r"^    [}\]]\)?;\s*$", text, re.M)
    if not end:
        raise Blocked("literal-" + name)
    text = text[:end.end()].strip().removeprefix("new Set(").removesuffix(";").removesuffix(")")
    # Only quoted strings, object keys and literal punctuation are accepted.
    tokens = re.compile(r'\s+|"(?:[^"\\]|\\.)*"|[a-zA-Z_][a-zA-Z_0-9]*(?=\s*:)|[{}\[\]:,+]|\d+')
    result = []
    index = 0
    concatenate = False
    for token in tokens.finditer(text):
        if token.start() != index:
            raise Blocked("unexpected-literal-" + name)
        index = token.end()
        value = token.group()
        if value.isspace():
            continue
        if value == "+":
            if not result or not result[-1].startswith('"') or concatenate:
                raise Blocked("string-expression")
            concatenate = True
        elif concatenate:
            if not value.startswith('"'):
                raise Blocked("string-expression")
            result[-1] = dumps(json.loads(result[-1]) + json.loads(value))
            concatenate = False
        else:
            if value in ("]", "}") and result[-1:] == [","]:
                result.pop()
            result.append(dumps(value) if value[0].isalpha() or value.startswith("_") else value)
    if index != len(text) or concatenate:
        raise Blocked("unparsed-" + name)
    return json_data("".join(result))


def parse_sources(sources):
    html = sources[BUILDER + "index.html"].decode("utf-8")
    license_text = sources["LICENSE"].decode("utf-8")
    if "MIT License" not in license_text or "Copyright (c) 2026 huh7i5" not in license_text:
        raise Blocked("license")
    data = literal(html, "PROMPT_DATA")
    extras = {name: literal(html, name) for name in ("PAPER_PRESETS", "ANTI_DEFENSIVE_DEFAULT",
              "ANTI_DEFENSIVE_TASKS", "SAMPLE_INPUTS", "STAGE_SHORT", "DIAGNOSTIC_DATA")}
    ui = html.split("    const UI_TEXT = {", 1)[1].split("    const el =", 1)[0]
    words = {key: re.findall(r"^\s+" + key + r': ("(?:[^"\\]|\\.)*")', ui, re.M)
             for key in ("rawPh", "emptyFallback")}
    if any(len(values) != 2 for values in words.values()):
        raise Blocked("paste-labels")
    for number, lang in enumerate(LANGS):
        stream = data[lang]
        stream.update({k: json.loads(items[number]) for k, items in words.items()})
        stream.update(presets=extras["PAPER_PRESETS"][lang], direct=extras["ANTI_DEFENSIVE_DEFAULT"][lang],
                      directTasks=extras["ANTI_DEFENSIVE_TASKS"], samples=extras["SAMPLE_INPUTS"][lang],
                      short=extras["STAGE_SHORT"][lang],
                      diagnostic=[{k: row[k] for k in ("id", "label", "summary", "tips", "primary", "recommended")}
                                  for row in extras["DIAGNOSTIC_DATA"][lang]])
    data["logic"] = {}
    for name, following in LOGIC:
        start = html.index("    function " + name + "(")
        end = (html.index("function " + following + "(", start) if following
               else html.index('\n    el("importFileBtn")', start))
        data["logic"][name] = digest(html[start:end].strip().encode())
    data["license"] = digest(sources["LICENSE"])
    chapter = json_data(sources[BUILDER + "examples/chapters.json"])
    evidence = json_data(sources[BUILDER + "examples/evidence.json"])
    data["demos"] = {
        "chapters": {key: [{k: item[k] for k in ("title", "status")} for item in demo["chapters"]]
                     for key, demo in chapter.items()},
        "evidence": [{k: item[k] for k in ("sentence", "reason", "section")} for item in evidence["links"]]
    }
    return data


def load_sources(root=ROOT, folder="upstream"):
    return {filename: read_bytes(root, folder + "/" + filename) for filename in SOURCE_FILES}


def load_rules(root=ROOT, anchors=True):
    def get(rel):
        return json_data(read_bytes(root, "custom_prompts/" + rel))
    tasks = {}
    for chapter in range(1, 11):
        rows = get(f"overlays/chapter-{chapter:02}.json")
        if any(key.split(".")[0] != str(chapter) or key in tasks for key in rows):
            raise Blocked("chapter-map")
        tasks.update(rows)
    if list(tasks) != IDS:
        raise Blocked("task-map")
    bundle = dict(tasks=tasks, styles=get("overlays/presets.json"), engineering=get("overlays/engineering.json"),
                  options=get("additions/options.json"), additions=get("additions/tasks.json"))
    if anchors:
        bundle["anchors"] = get("overlays/anchors.json")
    return bundle
