#!/usr/bin/env python3
"""roadbook —— 路书的维护脚本（只用 python3 标准库）。

一个项目 = 一个 HTML 文件 = 固定外壳（assets/shell.html）+ 数据岛（<script id="rb-data"> 里的 JSON）。
agent 是唯一写入者：所有写入都经本脚本——内存里改 → 整份自检 → 通过才落盘（rev +1）。

  rb.py init    <文件> --name 名字 [--kind content|media|tool|app|other|batch|event] [--one-liner 一句话] [--lang zh|en]
  rb.py check   <文件>                 自检：错误退出码 1，提醒不影响退出码
  rb.py apply   <文件> <请求.json|->   把页面「请求单」落进数据岛（全过才写）
  rb.py upgrade <文件>                 换成当前版本的外壳，数据原样保留
  rb.py outline <文件>                 打印给 agent 看的纯文本大纲
  rb.py show    <文件> <编号>           看某一条的全部字段（正文、验收、结果、附件……），改之前先看
  rb.py status  <文件> [--json]        各方面 空 / 有 / 需回看、断点、本轮在动的、建议的下一步（每次被叫到先跑它）
  rb.py set     <文件> <补丁.json|->   agent 改内容：JSON 补丁（见 SKILL.md「怎么改内容」），整份自检后才写
  rb.py note    <文件> --decide|--did|--open "…" [--ref C2,st5] [--detail "…"] [--new --title 标题] [--summary 概括] [--resolve T1#3]   记一笔会话摘要
  rb.py sessions <文件> [T3] [--all] [--open]   读会话摘要（最近一次展开；--open 只列还没定的）
  rb.py attach  add <文件> <编号> <源文件> [--label 标签] | rm <文件> <编号> <文件名> | ls <文件>   附件（D7）
设计见 references/design.md D3–D5。
"""
import argparse, datetime, functools, json, os, pathlib, re, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SHELL_PATH = os.path.join(HERE, "..", "assets", "shell.html")
# 改名前（buildbook，外壳第 26 版及以前）的文件用旧标记：数据岛 id="bb-data"、<meta name="buildbook-shell">。
# 读的时候新旧都认；写的时候一律换成技能自带的新外壳（见 write），所以旧标记只会出现在「还没被写过」的旧文件里。
# 按 id / name 找，不管标签上别的属性和属性顺序（st59）：有的云端空间 / 资料库存取 HTML 时会给标签加自己的属性、
# 调整顺序（实测 WorkBuddy 资料库：<script data-page-node-id="…" data-pnid-children="…" id="bb-data" type="application/json">）。
DATA_RE = re.compile(r'(<script\b(?=[^>]*\bid="(?:rb|bb)-data")[^>]*>)(.*?)(</script>)', re.S)
SHELL_VER_RE = re.compile(r'<meta\b(?=[^>]*\bname="(?:roadbook|buildbook)-shell")[^>]*\bcontent="(\d+)"')
REQ_KEYS = ("roadbook", "buildbook")  # 请求单标记：旧页面生成的（"buildbook": "request"）照收

# ---------- 多语言（i18n）----------
# 项目文件的 meta.lang 记语言："zh"（缺省，没有这个字段也是 zh）或 "en"。给人看的文字一律写成中文模板、经 tr() 出口：
# 中文模式原样输出（逐字不变）；英文模式用中文模板当键去查文件靠后的对照表 EN，查不到退回中文模板。
LANGS = ("zh", "en")
_LANG = "zh"      # 当前语言：load() 读到项目数据后设；带数据的纯函数用 uses_lang 包一层，调完还原（不串）
_PLAIN = False    # 控制台打不出 ✓ ⚠ ✗ 时为 True（fix_console 设），状态符号换成文字，并跟着语言走


def lang_of(d):
    """项目数据里记的语言；没记 / 记错了都按 zh（记错了由 validate 报错）。"""
    m = d.get("meta") if isinstance(d, dict) else None
    return "en" if isinstance(m, dict) and m.get("lang") == "en" else "zh"


def set_lang(lang):
    """设当前语言，返回原来的（调用方用它还原）。"""
    global _LANG, OK, ERR, WARN
    prev, _LANG = _LANG, ("en" if lang == "en" else "zh")
    if _PLAIN:
        OK, ERR, WARN = tr("[通过]"), tr("[错误]"), tr("[提醒]")
    return prev


def tr(tmpl, *args, **kw):
    """翻译出口：tr("中文模板 {0} {1}", 参数…)。占位用 {0} {1}（具名占位 {id} 走 kw）；要输出字面花括号写 {{ }}。
    中文模式也走同一个 format，所以中文输出与写死时逐字相同。英文模式查不到 / 译文占位对不上，退回中文模板。"""
    if _LANG == "en":
        en = EN.get(tmpl)
        if en:
            try:
                return en.format(*args, **kw)
            except (IndexError, KeyError, ValueError):
                pass
    return tmpl.format(*args, **kw)


_NO = object()


def trl(table, key, default=_NO):
    """查标签表并翻译：表里有的值过 tr()，没有的（用户自己写的值）原样返回（或给 default），不当模板。"""
    return tr(table[key]) if key in table else (key if default is _NO else default)


def uses_lang(pos=0):
    """装饰器：函数的第 pos 个参数是项目数据，调用期间按它的 meta.lang 设语言，返回时还原（测试里中英文样本交替调用，不串）。"""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            if len(a) <= pos or not isinstance(a[pos], dict):
                return fn(*a, **k)  # 没有项目数据（或顶层都不是对象）：沿用当前语言
            prev = set_lang(lang_of(a[pos]))
            try:
                return fn(*a, **k)
            finally:
                set_lang(prev)
        return wrapper
    return deco


class Warn(str):
    """请求单落盘时的提醒行：用类型标记，不靠文字开头认（英文开头不是「提醒」）。"""

KINDS = ["content", "media", "tool", "app", "other", "batch", "event"]
# ---------- 模式与类型（st50）----------
# 数据结构、自检、状态算法对所有类型是同一套；类型只是一份配置：叫法（labels）· 各方面的轻重（weight）· 关掉哪些断点（off）。
# 两种模式：create 创作（做出一个东西）/ do 做事（办成一件事）。类型 = 模式 + 少量覆盖；项目还能用 meta.labels 覆盖个别叫法。
# 轻重：must 必须（按原判据算「基本完整」）· light 可轻（有内容就算完整）· skip 可省（空着不催、不算进「搭蓝图 n / N」、不拦进入迭代期）。
# 这三张表必须是纯 JSON：外壳里有一份一样的，镜像测试逐字比。
PROFILES = {
    "create": {"name": "创作",
               "labels": {"why": "为什么", "personas": "画像", "journeys": "旅程", "scenarios": "场景", "capabilities": "需求",
                          "requirements": "约束", "design": "设计", "works": "作品", "plan": "计划", "users": "用户",
                          "cap": "需求项", "must_cap": "必须的需求项", "must": "必须", "should": "应该", "could": "可以",
                          "g_product": "产品设计", "g_tech": "技术设计", "t_biz": "功能", "t_tech": "技术", "t_pm": "梳理"},
               "weight": {"why": "must", "personas": "must", "journeys": "must", "scenarios": "must", "capabilities": "must",
                          "requirements": "must", "design": "must"},
               "off": []},
    "do": {"name": "做事",
           "labels": {"personas": "相关的人", "journeys": "过程", "capabilities": "要办成的事", "design": "方案", "works": "成果",
                      "users": "相关的人", "cap": "要办成的事", "must_cap": "必须办的事", "must": "必须办", "should": "最好办",
                      "could": "有空办", "g_product": "做法与口径", "g_tech": "安排与分工", "t_biz": "办事"},
           "weight": {"personas": "light", "journeys": "skip", "scenarios": "skip", "capabilities": "light", "design": "light"},
           "off": ["must_undelivered"]},
}
# 详略三档（st60）：对用户只说这三档；背后是逐个方面的轻重，还能用 prefs.weight 单独调某一块。「为什么」与计划不可省。
DEPTHS = {
    "lean": {"name": "精简", "weight": {"personas": "skip", "journeys": "skip", "scenarios": "skip", "capabilities": "light", "requirements": "skip", "design": "skip"}},
    "standard": {"name": "标准"},
    "full": {"name": "完整", "weight": {"why": "must", "personas": "must", "journeys": "must", "scenarios": "must", "capabilities": "must", "requirements": "must", "design": "must"}},
}
WEIGHTS = ["must", "light", "skip"]
# 这条断点要求哪些方面「完整」：其中任何一个不是「必须」，就不报（st60——断点跟着轻重走，不再只看模式）
GAP_NEEDS = {"persona_no_scenario": ["personas", "scenarios"], "scenario_uncovered": ["scenarios", "capabilities"],
             "no_product_design": ["design"], "no_tech_design": ["design"]}
EASE_AFTER = 3  # 起步期里计划已做完这么多条、还有「必须」的方面没补完整 → 提议从简
KIND_PROFILE = {
    "content": {"mode": "create", "name": "内容创作"}, "media": {"mode": "create", "name": "媒体创作"},
    "tool": {"mode": "create", "name": "小工具"}, "app": {"mode": "create", "name": "应用"}, "other": {"mode": "create", "name": "项目"},
    "batch": {"mode": "do", "name": "一批事务", "weight": {"capabilities": "must"}},
    "event": {"mode": "do", "name": "活动或出行", "labels": {"personas": "参与的人", "users": "参与的人"}},
}
LABEL_KEYS = list(PROFILES["create"]["labels"])
MAX_LABEL = 12


def base_labels():
    """创作类的叫法（页面外壳镜像的 PROFILES 表原样）过 tr()：没有项目数据时（prefs_text 不给 labels）用它。"""
    return {k: tr(v) for k, v in PROFILES["create"]["labels"].items()}


@uses_lang(0)
def profile_of(d):
    """这个项目的类型配置。叫法：创作的底 ← 模式 ← 类型 ← meta.labels；轻重：创作的底 ← 模式 ← 类型 ← 档位（prefs.depth）← prefs.weight。
    返回 {mode, name, labels, weight, off, depth}。"""
    meta = d.get("meta") or {}
    kp = KIND_PROFILE.get(meta.get("kind", "other")) or KIND_PROFILE["other"]
    base, mode = PROFILES["create"], PROFILES[kp["mode"]]
    labels = {k: tr(v) for k, v in {**base["labels"], **mode.get("labels", {}), **kp.get("labels", {})}.items()}
    own = meta.get("labels")  # 项目自己的叫法是用户写的：不翻译
    if isinstance(own, dict):
        labels.update({k: v for k, v in own.items() if k in base["labels"] and isinstance(v, str) and v.strip()})
    pr = d.get("prefs") if isinstance(d.get("prefs"), dict) else {}
    depth = pr.get("depth") if pr.get("depth") in DEPTHS else "standard"
    weight = {**base["weight"], **mode.get("weight", {}), **kp.get("weight", {}), **DEPTHS[depth].get("weight", {})}
    if isinstance(pr.get("weight"), dict):
        weight.update({k: v for k, v in pr["weight"].items() if k in base["weight"] and k != "why" and v in WEIGHTS})
    off = list(mode.get("off", [])) + [c for c, need in GAP_NEEDS.items() if any(weight[k] != "must" for k in need)]
    return {"mode": kp["mode"], "name": tr(kp["name"]), "labels": labels, "weight": weight, "off": off, "depth": depth}
STATUSES = ["new", "in-progress", "closed", "blocked", "skipped"]
PRIORITIES = ["must", "should", "could"]
# 「约束」的三个分组（需求页下半；上半是需求项 = capabilities，按 必须 / 应该 / 可以）
REQ_GROUPS = ["边界与非目标", "非功能需求", "假设与开放问题"]
# 「为什么」的三段没有编号：意见用这三个路径当 target
WHY_TARGETS = ["why.background", "why.goals", "why.nonGoals"]
DESIGN_GROUPS = ["概述", "产品设计", "技术设计"]
ENUM_VALUES = set(REQ_GROUPS) | set(DESIGN_GROUPS)  # 数据里存的中文枚举值；打印给人看时才翻译
FB_STATUSES = ["open", "done"]
# 协作偏好（st22）：可选的一块，没有就当全空。三个单选 + 两个文字列表 + 拒绝过的建议
PREF_ENUMS = {"level": ["", "novice", "skilled"], "write": ["", "draft", "direct"], "advice": ["", "recommend", "options"],
              "open": ["", "auto", "never"], "depth": ["", "lean", "standard", "full"], "digest": ["", "on", "off", "brief", "detailed"]}
PREF_LISTS = ["focus", "notes"]
PREF_TEXT = {"level": {"novice": "刚接触这类事：讲白话、多举例", "skilled": "熟手：说重点就行"},
             "write": {"draft": "先给我看草稿，点头了再写进去", "direct": "直接写进去，事后告诉我"},
             "advice": {"recommend": "直接给推荐", "options": "给几个选项我来挑"},
             "open": {"auto": "需要时帮我打开页面", "never": "别帮我打开页面，我自己开"},
             "depth": {"lean": "详略：精简——只留为什么、要做的事、计划", "standard": "详略：标准——按项目类型来", "full": "详略：完整——每个方面都认真做"},
             "digest": {"on": "会话的要点记进「会话」页", "off": "不用记会话摘要",
                        "brief": "会话摘要：简要——只记决定和还没定的", "detailed": "会话摘要：详细——连理由和细节也记"}}
# 集合 → 编号前缀（条目 st / is 单独处理）
PREFIX = {"personas": "P", "journeys": "J", "scenarios": "S", "capabilities": "C", "works": "W",
          "requirements": "R", "design": "D", "feedback": "F"}
ADDABLE = ["why", "personas", "journeys", "scenarios", "capabilities", "requirements", "design", "backlog", "works"]
# 必填字段（唯一一处；SKILL.md「字段速查」是它的文字镜像，tests 里有镜像测试）
REQUIRED = {"personas": ["name", "who"], "journeys": ["persona", "title"], "steps": ["stage", "doing"],
            "scenarios": ["persona", "title", "when", "want"], "capabilities": ["title"],
            "requirements": ["group", "title"], "design": ["group", "title"], "phase": ["title"], "sprint": ["title"],
            "item": ["title", "status"], "feedback": ["text"], "works": ["title"]}
ITER_RE = re.compile(r"(?i)\b(?:phase|sprint|story|issue)\s*\d+|#\d+|(?<![A-Za-z])(?:st|is)\d+\b")
BIG_ITEMS = 120  # 条目过这个数，提醒升级 minipm
# 附件（D7）：能挂附件的集合（条目另算）· 允许的扩展名 · 体积提醒线
ATTACHABLE = ["personas", "journeys", "scenarios", "capabilities", "requirements", "design", "works"]
# 作品（st33）：只记入口，不记清单。入口四种；状态三档；短文字入口有上限（长的放进文件，入口写 file）
WORK_KINDS = ["file", "folder", "url", "text"]
WORK_STATES = ["draft", "usable", "released"]
WORK_STATE_LABEL = {"draft": "草稿", "usable": "能用", "released": "已发布"}
# 作品的角色（st39）：成品 · 阶段版本（原型 / 试用版 / 草稿 / 演示）· 组成部分（设计稿 / 核心模块说明 / 数据集——有人会单独打开它的）
WORK_ROLES = ["final", "preview", "part"]
WORK_ROLE_LABEL = {"final": "成品", "preview": "阶段版本", "part": "组成部分"}
MAX_WORK_TEXT = 2000
BIG_WORKS = 10  # 超过这个数，多半记得太细了
SKIP_DIRS = {".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv", ".idea", ".vscode"}
MAX_SCAN_FILES = 200000
# 蓝图条目的确定度（st44）：缺省「确定」不显示；已废弃不删、要写理由，不算进断点 / 覆盖 / 基本完整
CERTAINTY = ["pending", "settled", "questioned", "retired"]
CERTAINTY_LABEL = {"pending": "待定", "settled": "确定", "questioned": "存疑", "retired": "已废弃"}
CERT_COLLS = ["personas", "journeys", "scenarios", "capabilities", "requirements", "design"]
# 上级层级（st45）：需求项 / 设计 / 作品可挂在同类条目下，最多三层；编号不变
TREE_COLLS = ["capabilities", "design", "works"]
MAX_DEPTH = 3
# 计划条目的类型（st44）：st = 功能〔缺省〕/ 技术 / 梳理（文档、流程、讨论、验证假设）；is = 缺陷〔缺省〕/ 改进 / 流程 / 设计 / 配置
ITEM_TYPES = {"st": ["biz", "tech", "pm"], "is": ["bug", "enhancement", "process", "design", "config"]}
ITEM_TYPE_LABEL = {"biz": "功能", "tech": "技术", "pm": "梳理", "bug": "缺陷", "enhancement": "改进", "process": "流程", "design": "设计", "config": "配置"}
# 作品的历史版本（st42）：只在值得留底的时刻存；快照副本有上限，太大的记外部引用（git 提交 / 带版本的网址）
MAX_SNAP_BYTES = 50 * 1024 * 1024
MAX_SNAP_FILES = 2000
ATT_EXTS = ["png", "jpg", "jpeg", "webp", "gif", "svg", "html", "htm", "pdf", "txt"]  # pdf / txt：订单、机票、确认信（st51）
# 条目的期限 · 负责人 · 等待（st51）：都可选，填了才显示。等待 = 受阻 + 写明在等什么（到哪天）；状态不是受阻时写入会自动去掉。
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_OWNER = 40
MAX_WAIT = 120
DUE_SOON_DAYS = 3  # 还有几天以内算「快到期」
DEADLINE_CODES = ("overdue", "due_soon", "waiting_due")


def is_date(v):
    if not (isinstance(v, str) and DATE_RE.match(v)):
        return False
    try:
        datetime.date.fromisoformat(v)
        return True
    except ValueError:
        return False


def is_waiting(it):
    return it.get("status") == "blocked" and isinstance(it.get("waiting"), dict)
MAX_ATT_BYTES = 2 * 1024 * 1024
MAX_ATT_TOTAL = 30 * 1024 * 1024
LABEL_BAD = re.compile(r'[/\\:*?"<>|]')

# 状态符号：控制台 / 管道编码打不出来时（Windows 上 agent 经管道读输出，常是 GBK）换成文字，绝不因打印而崩
OK, ERR, WARN = "✓", "✗", "⚠"


def fix_console():
    global _PLAIN
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(errors="replace")  # 兜底：连中文都打不出（ascii）时显示成 ?，不抛异常
        except (AttributeError, ValueError):
            pass
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        "✓✗⚠".encode(enc)
    except (UnicodeEncodeError, LookupError):
        _PLAIN = True
        set_lang(_LANG)  # 刷新状态符号（英文模式是 [OK] [ERROR] [WARN]）


def today():
    return datetime.date.today().isoformat()


def fail(msg, code=2):
    print(ERR + " " + msg, file=sys.stderr)
    sys.exit(code)


# ---------- 读写 ----------

def read_shell():
    with open(SHELL_PATH, encoding="utf-8") as f:
        return f.read()


def shell_version(text):
    m = SHELL_VER_RE.search(text)
    return int(m.group(1)) if m else 0


def dump_data(data):
    # indent=1：数组元素每项一行，git diff 好读；`</` 转义成 `<\/`，免得截断 <script>
    return json.dumps(data, ensure_ascii=False, indent=1).replace("</", "<\\/")


def render(shell, data):
    m = DATA_RE.search(shell)
    if not m:
        fail(tr("外壳里找不到数据岛 <script id=\"rb-data\">（技能自带的 assets/shell.html 坏了）"))
    return shell[:m.start(2)] + "\n" + dump_data(data) + "\n" + shell[m.end(2):]


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        fail(tr("读不了 {0}：{1}", path, e))
    m = DATA_RE.search(text)
    if not m:
        fail(tr("{0} 里找不到数据岛 <script type=\"application/json\" id=\"rb-data\">——不是 roadbook 文件，或外壳被改坏了", path))
    raw = m.group(2)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        if re.search(r'"lang"\s*:\s*"en"', raw):
            set_lang("en")  # 数据读不出来，只能从原文里瞄一眼语言：记着 en 就用英文报错
        fail(tr("数据岛不是合法 JSON：第 {0} 行第 {1} 列 {2}", e.lineno, e.colno, e.msg), 1)
    if isinstance(data, dict):
        data.setdefault("works", [])  # 作品（st33）之前的文件没有这一块
    set_lang(lang_of(data))  # CLI 一次只处理一份项目：读到数据就按它的语言说话（main 收尾时还原）
    return text, raw, data


# 每一版外壳给用户带来了什么（白话；写入时自动升级、status / upgrade 提示都用它。测试守着「当前版本必须有一条」）
SHELL_NEWS = {
    36: "页面和脚本的输出可以是英文了：项目文件里记着用哪种语言，建手册时由 AI 按你说话的语言定",
    6: "总览底部多了「我们怎么配合」",
    7: "页面开着时，AI 改了文件会自己刷新",
    8: "可以设置要不要 AI 帮你打开页面",
    9: "顶部显示现在是起步期还是迭代期；「全貌」改叫「蓝图」；点「第 N 版」看每版改了什么；阶段 / 迭代带编号，点阶段看它的迭代",
    10: "迭代跨阶段连续编号；页面外壳会随 AI 的下一次修改自动升级",
    11: "修改记录显示全部、可以滚动，还能按关键词 / 日期 / 版本号筛选；每条带时间（按你电脑的时区显示）",
    12: "「更新于」按你电脑的时区显示日期",
    13: "总览的计划区块成了卡片盒：点阶段换迭代、点迭代换条目，都不离开总览",
    14: "新增「作品」页签：做出来的东西在哪、怎么试、做到哪一步，一页看清",
    15: "蓝图环多了第八珠「作品」：做出来的东西也在环上，阶段做完还没兑现的必须需求会提醒",
    16: "总览卡片盒先说已完成几件，再列最近完成、正在做、接下来要做的；迭代多了也会折叠",
    17: "计划页签可以选显示到阶段 / 迭代 / 条目，每个阶段和迭代能单独收起，还能按类型、状态、关键词筛选，附带统计",
    18: "作品分成品、阶段版本、组成部分三组显示：原型、草稿、设计稿这些中间产物也能记下来",
    19: "总览会在该细化下一批、远处计划写得太细、或该停下来盘整时给个节奏提示",
    20: "迭代和阶段做完时会提醒写一句回顾，计划页在标题下显示回顾",
    21: "作品可以留历史版本：展开「历史版本」就能看到当时的文字、打开当时的副本",
    22: "计划页的状态筛选改成一排可多选的按钮（带条数），还有「只看没做完」一键选中",
    23: "蓝图里的条目可以标「还没定」「有疑问」「已废弃」（废弃的收在每页底部）；计划条目可以分类型（功能 / 技术 / 梳理……）",
    24: "需求项、设计、作品可以分层（最多三层）：子条目缩进在上级里，第三层默认收起",
    25: "内容多的页签（8 张卡片以上）顶部会出现搜索框，有「还没定 / 有疑问」时还能一键只看它们",
    35: "左上角「路书」的说明里多了项目主页的地址（GitHub 与 Gitee 镜像）",
    34: "总览的环上，各方面下面那行「迭代 …」小字改成和别处一致的写法（迭代 1.1）",
    33: "交给 AI 的请求办完后会自己从请求单里消失，并列进下面的历史；请求单和历史都可以收起；左上角「路书」旁多了一个说明：它是什么、现在做不到什么",
    32: "迭代的序号改成带阶段的写法：阶段 2 里的第一个迭代是「迭代 2.1」。序号只表示现在排在哪，调了顺序会跟着变",
    31: "计划里的阶段和迭代也能点开看目标、怎么算做完、回顾；页面自己刷新后筛选和展开的地方保持原样；改「我们怎么配合」只交改动的那一项，会话摘要可选简要 / 详细",
    30: "多了「会话」页签：每次对话的要点、决定、还没定的问题都记在这，能跨会话搜索；「我们怎么配合」里可以选详略（精简 / 标准 / 完整）",
    29: "条目可以写期限、谁来办、在等什么：快到期和过期的排在最前，等别人回复的不再显示成「卡住了」；附件可以挂 PDF 和文本",
    28: "项目可以是「做成一件事」了（一批事务、活动或出行）：这类项目换一套叫法，用不上的页签收进「更多」，不再催着补",
    27: "改名了：「造物手册」现在叫「路书」（roadbook）。内容和用法都不变，文件名不用改；以后请 AI 跑的脚本叫 rb.py",
    26: "「帮我补充」多了「意见历史」：你提过的意见（处理完的也在）原文与处理说明都在这，能按关键词、状态、时间段筛选",
}


NEWS_PINNED = {27}  # 跨过这一版就一定要说的更新：改名（否则用户不知道「路书」是什么）
NEWS_MAX = 2  # 一次跨很多版时只说最新的几条，其余给个数：整串说出来没人读，最要紧的（比如改名）也会被淹掉


def shell_news(frm, to):
    vers = [v for v in range(frm + 1, to + 1) if v in SHELL_NEWS]
    if len(vers) <= NEWS_MAX:
        return tr("；").join(tr(SHELL_NEWS[v]) for v in vers)
    keep = [v for v in vers if v in NEWS_PINNED][:NEWS_MAX]  # 一定要说的（改名）先占位，剩下的位置给最新的
    keep += [v for v in reversed(vers) if v not in keep][:NEWS_MAX - len(keep)]
    return tr("{0}；另有 {1} 项更新", tr("；").join(tr(SHELL_NEWS[v]) for v in keep), len(vers) - len(keep))


@uses_lang(1)
def write(path, data, msg="", log=True):
    """整份自检通过才落盘；rev +1、updated 换成今天、修改记录追加一行（st27）。
    项目文件的外壳比技能自带的旧 → 顺手换成新外壳（数据不动，st30）；比技能还新 → 原样保留，不降级。"""
    with open(path, encoding="utf-8") as f:
        old = f.read()
    stamp_items(old, data)
    mine, cur = shell_version(old), shell_version(read_shell())
    upgrade = mine < cur
    heal = mine == cur and shell_differs(old)  # 同版本却和技能自带的外壳不一样（被云端空间改过 / 被手改）：写入时换回原样（st59）
    if upgrade:
        news = shell_news(mine, cur)
        msg = (msg or "") + (tr("（页面升级到第 {0} 版：{1}）", cur, news) if news else tr("（页面升级到第 {0} 版）", cur))
    data["meta"]["rev"] = int(data["meta"].get("rev", 0)) + 1
    data["meta"]["updated"] = today()
    if log or upgrade:  # 只记会话摘要的那次写入不进修改记录（它不是内容改动）；顺带升级了页面才记一句
        log_add(data, msg)
    for w in data.get("works") or []:
        if isinstance(w, dict) and isinstance(w.get("entry"), dict):
            w["summary"] = work_summary(path, w["entry"])
    if not data["meta"].get("baselineAt") and all(v == 1 for v in baseline_of(data).values()):
        data["meta"]["baselineAt"] = today()  # 蓝图立起来了：此后进入迭代期，不再退回起步期（design D8）
    errs, _ = validate(data)
    if errs:
        for e in errs:
            print(ERR + " " + e, file=sys.stderr)
        fail(tr("写入前自检不过，文件一个字节都没改"), 1)
    if upgrade or heal:
        new = render(read_shell(), data)
    else:
        m = DATA_RE.search(old)
        new = old[:m.start(2)] + "\n" + dump_data(data) + "\n" + old[m.end(2):]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(new)
    os.replace(tmp, path)
    write_rev(path, data, shell_version(new))
    if heal:
        print(tr("（顺手把页面外壳换回了原样：它在存取时被改过，数据没动）"))
    if log and not digest_off(data):  # 改了内容却好几次没记摘要：在这条它反正要看的输出里提醒（st61）
        behind = notes_behind(data)
        if behind is None or behind >= note_nudge(data):
            print(tr("提醒：这本路书还没有会话摘要——有了决定、做完一段、留了没定的问题，就记一笔：`rb.py note <文件> --decide / --did / --open \"…\" [--ref 编号]`（新对话的第一笔加 --new --title）")
                  if behind is None else
                  tr("提醒：上一笔会话摘要之后又写了 {0} 次——有了决定、做完一段、留了没定的问题，就记一笔：`rb.py note <文件> --decide / --did / --open \"…\" [--ref 编号]`（新对话的第一笔加 --new --title）", behind))


# ---------- 版本文件：让打开着的页面自己刷新（st24） ----------
# 双击打开的页面读不了自己（fetch / XHR 被浏览器拒），但能用 <script> 加载旁边的 .js：
# 每次写入后在项目文件旁写 <文件名>.rev.js，页面定时加载它，版本变了就整页刷新。它只是信号，数据仍只在 html 里。

# ---------- 条目的开始 / 完成时刻（st36）：对比盘上的旧状态自动记，不靠 agent ----------

def stamp_items(old_text, data):
    m = DATA_RE.search(old_text)
    try:
        before = {it.get("id"): it.get("status") for it in all_items(json.loads(m.group(2)))} if m else {}
    except (json.JSONDecodeError, AttributeError, TypeError):
        before = {}
    now = now_utc()
    for it in all_items(data):
        st, was = it.get("status"), before.get(it.get("id"))
        if st == "in-progress" and was != "in-progress" and not it.get("startedAt"):
            it["startedAt"] = now
        if st == "closed" and was != "closed" and not it.get("closedAt"):
            it["closedAt"] = now
        if "waiting" in it and st != "blocked":
            del it["waiting"]  # 不再受阻，就不是在等了（st51）


# ---------- 作品的组成概况（st33）：由 rb.py 算，不手写 ----------

def work_path(book, value):
    """作品入口的路径：相对路径按手册所在文件夹算。"""
    return value if os.path.isabs(value) else os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(book)), value))


def work_summary(book, entry):
    kind, val = entry.get("kind"), str(entry.get("value") or "")
    if kind == "text":
        return {"chars": len(val)}
    if kind not in ("file", "folder"):
        return {}
    fp = work_path(book, val)
    if kind == "file":
        if not os.path.isfile(fp):
            return {"missing": True}
        return {"files": 1, "bytes": os.path.getsize(fp), "types": [[os.path.splitext(fp)[1].lower() or tr("（无扩展名）"), 1]]}
    if not os.path.isdir(fp):
        return {"missing": True}
    n, size, types, capped = 0, 0, {}, False
    for dp, dns, fns in os.walk(fp):
        dns[:] = [x for x in dns if x not in SKIP_DIRS and not x.startswith(".")]
        for fn in fns:
            if fn.startswith("."):
                continue
            n += 1
            try:
                size += os.path.getsize(os.path.join(dp, fn))
            except OSError:
                pass
            ext = os.path.splitext(fn)[1].lower() or tr("（无扩展名）")
            types[ext] = types.get(ext, 0) + 1
            if n >= MAX_SCAN_FILES:
                capped = True
                break
        if capped:
            break
    out = {"files": n, "bytes": size, "types": sorted(([k, v] for k, v in types.items()), key=lambda kv: (-kv[1], kv[0]))[:4]}
    if capped:
        out["capped"] = True
    return out


def summary_text(sm):
    if not sm:
        return ""
    if sm.get("missing"):
        return tr("入口找不到了")
    if "chars" in sm:
        return tr("{0} 字", sm['chars'])
    mb = sm.get("bytes", 0) / 1048576
    size = f"{mb:.1f} MB" if mb >= 0.1 else f"{max(1, round(sm.get('bytes', 0) / 1024))} KB"
    nf = sm.get("files", 0)
    files = tr("至少 {0:,} 个文件", nf) if sm.get("capped") else tr("{0:,} 个文件", nf)
    types = " ".join(t for t, _ in sm.get("types", [])[:3])
    return tr("{0} · {1} · 主要 {2}", files, size, types) if types and nf > 1 else tr("{0} · {1}", files, size)


# ---------- 修改记录（st27）：每次写入记一行白话，只增不删 ----------

COLL_LABEL = {"works": "作品", "personas": "画像", "journeys": "旅程", "scenarios": "场景", "capabilities": "需求项", "requirements": "约束",
              "design": "设计", "backlog": "想法", "feedback": "意见", "plan": "阶段", "sprints": "迭代", "items": "条目"}
STATUS_LABEL = {"new": "未开始", "in-progress": "进行中", "closed": "完成", "blocked": "受阻", "skipped": "不做", "open": "待处理", "done": "已处理"}
ID_RE = re.compile(r"^([PJSCRDFW]|st|is|ph|sp)[1-9]\d*$")
MAX_LOG_TEXT = 200
NO_IMPACT = "无"  # 数据枚举：条目的 impact 一个都没改写时存的值（比较、存取用原值，不翻译）


AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")  # 时刻一律 UTC、带 Z（页面按浏览器所在时区显示）


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log_add(data, msg):
    text = " ".join(str(msg or "").split())[:MAX_LOG_TEXT] or tr("（没写说明）")
    data.setdefault("log", []).append({"rev": data["meta"]["rev"], "date": today(), "at": now_utc(), "text": text})


def describe_patch(patch, labels=None):
    """agent 没写 --msg 时，按补丁自动生成一句白话。labels：这个项目的叫法（没给就用创作类的）。"""
    out = []
    L = labels or {}
    coll = {**{k: tr(v) for k, v in COLL_LABEL.items()}, **{k: L[v] for k, v in (("works", "works"), ("personas", "personas"), ("journeys", "journeys"), ("scenarios", "scenarios"),
                                               ("capabilities", "cap"), ("requirements", "requirements"), ("design", "design")) if v in L}}
    for pair in patch.get("set", []):
        if not (isinstance(pair, list) and len(pair) == 2):
            continue
        path, val = str(pair[0]), pair[1]
        segs = path.split(".")
        ids = [x for x in segs if ID_RE.match(x)]
        if segs[-1] == "+":
            lbl = coll.get(segs[-2], segs[-2])
            out.append(tr("新增{0} {1}", lbl, val.get('id', '') if isinstance(val, dict) else '').strip())
        elif path == "prefs.depth":
            out.append(tr("详略改为「{0}」", tr(DEPTHS[val]["name"]) if val in DEPTHS else (val or tr("标准"))))
        elif segs[:2] == ["prefs", "weight"]:
            out.append(tr("单独调了某些方面的详略"))
        elif segs[0] == "prefs":
            out.append(tr("改了协作偏好"))
        elif path == "meta.name":
            out.append(tr("项目名改为「{0}」", val))
        elif segs[-1] == "certainty" and ids:
            out.append(tr("{0} 改为{1}", ids[-1], trl(CERTAINTY_LABEL, val)))
        elif segs[-1] == "review" and ids:
            out.append(tr("给 {0} 写了回顾", ids[-1]))
        elif segs[-1] == "status" and ids:
            out.append(tr("{0} 状态改为{1}", ids[-1], trl(STATUS_LABEL, val)))
        elif ids:
            out.append(tr("改了 {0}", ids[-1]) if segs[-1] == ids[-1] else tr("改了 {0} 的 {1}", ids[-1], segs[-1]))
        else:
            out.append(tr("改了 {0}", path))
    for path in patch.get("remove", []):
        segs = str(path).split(".")
        out.append(tr("删了 {0}", segs[-1]))
    out = list(dict.fromkeys(out))
    head = tr("；").join(out[:3])
    return tr("{0} 等 {1} 处", head, len(out)) if len(out) > 3 else head


# ---------- 会话摘要（st61）：谈了什么、定了什么、还有什么没定——修改记录记「文件动了哪里」，这里记「为什么」 ----------
# sessions: [{id: "T1", title, summary, startedAt, updatedAt, revFrom, revTo,
#             points: [{n, kind: decision 决定 / done 做了 / open 还没定, text, at, refs: [编号…], details: [细节…], resolvedIn: "T3"}]}]
POINT_KINDS = ["decision", "done", "open"]
POINT_LABEL = {"decision": "决定", "done": "做了", "open": "还没定"}
SESSION_RE = re.compile(r"^T[1-9]\d*$")
MAX_SESSION_TITLE = 40
MAX_SESSION_SUMMARY = 160
MAX_POINT = 200
MAX_POINTS = 60
MAX_DETAILS = 6
MAX_REFS = 12
SESSION_GAP_HOURS = 6   # 离上一笔摘要超过这么久再记，算新的一次会话（新对话的第一笔最好明说 --new）
NOTE_NUDGE = 3          # 上一笔摘要之后又写了这么多次文件，写入命令就提醒记一笔（标准档）
MAX_SCOPE_ACCEPT = 8    # 阶段 / 迭代「怎么算做完」最多几条
# 摘要的详略（st64，prefs.digest）：不说 / on = 标准；brief 简要（只记决定和还没定的）；detailed 详细（连理由、细节也记）；off 不记
DIGEST_NUDGE = {"brief": 6, "detailed": 2}
DIGEST_HOW = {"brief": "简要——只记决定和还没定的问题，一次对话两三条，不挂细节",
              "detailed": "详细——决定、做了什么、还没定的都记，带上理由和被放弃的选项（--detail）"}


def digest_level(d):
    v = ((d.get("prefs") or {}).get("digest") or "")
    return v if v in ("brief", "detailed", "off") else "standard"


def note_nudge(d):
    return DIGEST_NUDGE.get(digest_level(d), NOTE_NUDGE)


def validate_sessions(ss, E):
    """会话摘要（可选；页面里的 validateData 同一套）。关联的编号只查形状、不查存在——条目后来删了，旧摘要不该让文件报错。"""
    if ss is None:
        return
    if not isinstance(ss, list):
        E.append(tr("sessions（会话摘要）应为数组"))
        return
    seen = set()
    for i, x in enumerate(ss, 1):
        if not isinstance(x, dict) or not (isinstance(x.get("id"), str) and SESSION_RE.match(x["id"])):
            E.append(tr("sessions[{0}]：id 应形如 T1", i))
            continue
        w = x["id"]
        if w in seen:
            E.append(tr("会话编号 {0} 重复", w))
        seen.add(w)
        if not (isinstance(x.get("title"), str) and x["title"].strip() and len(x["title"]) <= MAX_SESSION_TITLE):
            E.append(tr("{0}：title 应为 1–{1} 个字的文字", w, MAX_SESSION_TITLE))
        if not (isinstance(x.get("summary", ""), str) and len(x.get("summary", "")) <= MAX_SESSION_SUMMARY):
            E.append(tr("{0}：summary 应为不超过 {1} 个字的文字", w, MAX_SESSION_SUMMARY))
        for k in ("startedAt", "updatedAt"):
            if not (isinstance(x.get(k), str) and AT_RE.match(x[k])):
                E.append(tr("{0}：{1} 应为 UTC 时刻（形如 2026-11-27T16:12:00Z）", w, k))
        for k in ("revFrom", "revTo"):
            if k in x and not isinstance(x[k], int):
                E.append(tr("{0}：{1} 应为整数", w, k))
        pts = x.get("points", [])
        if not isinstance(pts, list) or len(pts) > MAX_POINTS:
            E.append(tr("{0}：points 应为数组（最多 {1} 条）", w, MAX_POINTS))
            continue
        ns = set()
        for j, pt in enumerate(pts, 1):
            t = tr("{0} 的第 {1} 条要点", w, j)
            if not isinstance(pt, dict):
                E.append(tr("{0} 应为对象", t))
                continue
            if not isinstance(pt.get("n"), int) or pt["n"] in ns:
                E.append(tr("{0}：n 应为不重复的整数", t))
            ns.add(pt.get("n"))
            if pt.get("kind") not in POINT_KINDS:
                E.append(tr("{0}：kind 应为 {1} 之一，实为 {2!r}", t, ' / '.join(POINT_KINDS), pt.get('kind')))
            if not (isinstance(pt.get("text"), str) and pt["text"].strip() and len(pt["text"]) <= MAX_POINT):
                E.append(tr("{0}：text 应为 1–{1} 个字的文字", t, MAX_POINT))
            if "at" in pt and not (isinstance(pt["at"], str) and AT_RE.match(pt["at"])):
                E.append(tr("{0}：at 应为 UTC 时刻", t))
            refs = pt.get("refs", [])
            if not (isinstance(refs, list) and len(refs) <= MAX_REFS and all(isinstance(r, str) and r.strip() and len(r) <= 24 for r in refs)):
                E.append(tr("{0}：refs 应为编号数组（最多 {1} 个）", t, MAX_REFS))
            det = pt.get("details", [])
            if not (isinstance(det, list) and len(det) <= MAX_DETAILS and all(isinstance(r, str) and r.strip() and len(r) <= MAX_POINT for r in det)):
                E.append(tr("{0}：details 应为文字数组（最多 {1} 条，每条不超过 {2} 个字）", t, MAX_DETAILS, MAX_POINT))
            if "resolvedIn" in pt and not (pt.get("kind") == "open" and isinstance(pt["resolvedIn"], str) and SESSION_RE.match(pt["resolvedIn"])):
                E.append(tr("{0}：resolvedIn 只用在「还没定」的要点上，值是会话编号（T3）", t))


def digest_off(d):
    return ((d.get("prefs") or {}).get("digest") or "") == "off"


def notes_behind(d):
    """上一笔摘要之后又写了几次文件；一次都没记过返回 None。"""
    ss = d.get("sessions") or []
    if not ss:
        return None
    return int((d.get("meta") or {}).get("rev", 0)) - max(int(x.get("revTo", 0)) for x in ss)


def open_points(d):
    """还没定、也没标已解决的要点：[(会话, 要点)]，新的在前。"""
    return [(x, pt) for x in reversed(d.get("sessions") or []) for pt in x.get("points", []) if pt.get("kind") == "open" and not pt.get("resolvedIn")]


@uses_lang(0)
def note_apply(data, a):
    """把命令行上的一笔摘要落进 data（就地改，由调用方写盘）。没有要记的返回 None；否则返回给人看的一句。
    会话的归属：--new 明说新会话；否则离上一笔不到 SESSION_GAP_HOURS 就接着记，超过就新开一次。"""
    pts = [(k, t.strip()) for k, lst in (("decision", a.decide), ("done", a.did), ("open", a.open_)) for t in (lst or []) if t.strip()]
    resolve = list(a.resolve or [])
    title, summary = (a.title or "").strip(), (a.summary or "").strip()
    if not (pts or resolve or title or summary or a.new):
        return None
    if a.detail and len(pts) != 1:
        raise ValueError(tr("--detail 只能跟一条要点一起用（一次命令记一条，细节挂在它下面）"))
    ss = data.setdefault("sessions", [])
    now = now_utc()
    last = ss[-1] if ss else None
    fresh = a.new or last is None
    if last is not None and not fresh:
        gap = datetime.datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ") - datetime.datetime.strptime(last["updatedAt"], "%Y-%m-%dT%H:%M:%SZ")
        fresh = gap.total_seconds() > SESSION_GAP_HOURS * 3600
    rev_next = int(data["meta"].get("rev", 0)) + 1
    if fresh:
        num = max([int(x["id"][1:]) for x in ss if SESSION_RE.match(str(x.get("id", "")))] or [0]) + 1
        cur = {"id": f"T{num}", "title": title or tr("会话 {0}", num), "summary": "", "startedAt": now, "updatedAt": now, "revFrom": rev_next, "revTo": rev_next, "points": []}
        ss.append(cur)
    else:
        cur = last
        if title:
            cur["title"] = title
    if summary:
        cur["summary"] = summary
    refs = [r.strip() for chunk in (a.ref or []) for r in chunk.replace("，", ",").split(",") if r.strip()]
    n = max([pt.get("n", 0) for pt in cur["points"] if isinstance(pt.get("n"), int)] or [0])
    for kind, text in pts:
        n += 1
        pt = {"n": n, "kind": kind, "text": text, "at": now}
        if refs:
            pt["refs"] = refs
        if a.detail:
            pt["details"] = [x.strip() for x in a.detail if x.strip()]
        cur["points"].append(pt)
    for tag in resolve:  # T1#3：把那条「还没定」标成在这次会话里定了
        m = re.match(r"^(T[1-9]\d*)#(\d+)$", tag.strip())
        hit = m and next((pt for x in ss if x["id"] == m.group(1) for pt in x["points"] if pt.get("n") == int(m.group(2))), None)
        if not hit or hit.get("kind") != "open":
            raise ValueError(tr("--resolve {0}：找不到这条「还没定」的要点（写法 T1#3；`rb.py sessions <文件> --open` 列出全部）", tag))
        hit["resolvedIn"] = cur["id"]
    cur["updatedAt"], cur["revTo"] = now, rev_next
    bits = [tr("{0} {1} 条", tr(POINT_LABEL[k]), sum(1 for kk, _ in pts if kk == k)) for k in POINT_KINDS if any(kk == k for kk, _ in pts)]
    if resolve:
        bits.append(tr("标了 {0} 条已定", len(resolve)))
    head = tr("{0}「{1}」（新的一次会话）", cur['id'], cur['title']) if fresh else tr("{0}「{1}」", cur['id'], cur['title'])
    return tr("{0}：{1}", head, " · ".join(bits)) if bits else head


def add_note_args(p):
    p.add_argument("--decide", action="append", help="记一条决定（可重复）")
    p.add_argument("--did", action="append", help="记一条做了什么（可重复）")
    p.add_argument("--open", dest="open_", action="append", help="记一条还没定的问题（可重复）")
    p.add_argument("--ref", action="append", help="这一笔关联的编号，逗号分隔（C2,st5）")
    p.add_argument("--detail", action="append", help="挂在这条要点下面的细节（可重复；一次只能跟一条要点）")
    p.add_argument("--resolve", action="append", help="把某条「还没定」标成已定：T1#3")
    p.add_argument("--new", action="store_true", help="新对话的第一笔：新开一次会话")
    p.add_argument("--title", default="", help="这次会话的标题（十来个字）")
    p.add_argument("--summary", default="", help="这次会话的一句话概括（随时可改）")


def cmd_note(a):
    _, _, data = load(a.file)
    try:
        said = note_apply(data, a)
    except ValueError as e:
        fail(tr("{0} —— 文件一个字节都没改", e), 1)
    if not said:
        fail(tr("没有要记的：至少给一个 --decide / --did / --open / --resolve / --title / --summary（或 --new 新开一次会话）"), 1)
    write(a.file, data, "", log=False)
    print(OK + " " + tr("已记进会话摘要 {0}（rev {1}）", said, data['meta']['rev']))


def fmt_session(x, full=True):
    pts = x.get("points", [])
    cnt = " · ".join(f"{tr(POINT_LABEL[k])} {sum(1 for pt in pts if pt.get('kind') == k)}" for k in POINT_KINDS if any(pt.get("kind") == k for pt in pts))
    out = [tr("{0}「{1}」创建 {2} · 更新 {3} · rev {4}–{5}", x['id'], x.get('title', ''), x.get('startedAt'), x.get('updatedAt'), x.get('revFrom'), x.get('revTo')) + (f" · {cnt}" if cnt else "")]
    if x.get("summary"):
        out.append("  " + tr("概括：{0}", x["summary"]))
    if full:
        for pt in pts:
            tail = (" ← " + " ".join(pt["refs"]) if pt.get("refs") else "") + (tr("（已在 {0} 定了）", pt['resolvedIn']) if pt.get("resolvedIn") else "")
            out.append(f"  {x['id']}#{pt.get('n')} [{trl(POINT_LABEL, pt.get('kind'))}] {pt.get('text')}{tail}")
            out += ["      - " + dt for dt in pt.get("details", [])]
    return out


def cmd_sessions(a):
    _, _, d = load(a.file)
    ss = d.get("sessions") or []
    if not ss:
        print(tr("还没有会话摘要（`rb.py note <文件> --decide / --did / --open \"…\"` 记第一笔）"))
        return
    if a.open_only:
        ops = open_points(d)
        print(tr("还没定的 {0} 条：", len(ops)) if ops else tr("没有还没定的问题"))
        for x, pt in ops:
            print(f"  {x['id']}#{pt['n']} {pt['text']}" + (" ← " + " ".join(pt["refs"]) if pt.get("refs") else ""))
        return
    if a.id:
        hit = next((x for x in ss if x["id"] == a.id), None)
        if not hit:
            fail(tr("找不到会话 {0}（现有：{1}）", a.id, tr("、").join(x['id'] for x in ss)))
        print("\n".join(fmt_session(hit)))
        return
    for x in reversed(ss):  # 新的在上；最近一次展开，其余只列一行（--all 全展开）
        print("\n".join(fmt_session(x, full=a.all or x is ss[-1])))


def validate_log(lg, E):
    if lg is None:
        return
    if not isinstance(lg, list):
        E.append(tr("log（修改记录）应为数组"))
        return
    for n, x in enumerate(lg, 1):
        if not isinstance(x, dict) or not str(x.get("text", "")).strip():
            E.append(tr("log[{0}]：text 必填（这一版改了什么）", n))
        elif not isinstance(x.get("rev"), int):
            E.append(tr("log[{0}]：rev 应为整数", n))
        elif "at" in x and not (isinstance(x["at"], str) and AT_RE.match(x["at"])):
            E.append(tr("log[{0}]：at 应为 UTC 时刻（形如 2026-11-27T16:12:00Z），实为 {1!r}", n, x['at']))


def rev_path(path):
    return re.sub(r"(?i)\.html?$", "", os.path.abspath(path)) + ".rev.js"


def write_rev(path, data, shell_ver):
    body = json.dumps({"rev": data["meta"].get("rev", 0), "shell": shell_ver})
    tmp = rev_path(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        # 两个名字都写：还开着的旧页面（改名前的外壳）等的是 __bbRev，靠它发现「有新版」并刷新成新外壳
        f.write("window.__rbRev = window.__bbRev = " + body + ";\n")
    os.replace(tmp, rev_path(path))


@uses_lang(1)
def check_rev(path, data, shell_ver):
    """版本文件缺了 / 对不上：只是页面不会自动刷新，算提醒。返回提醒列表。"""
    rp = rev_path(path)
    name = os.path.basename(rp)
    if not os.path.isfile(rp):
        return [tr("旁边没有 {0}：打开着的页面不会自动刷新——下一次写入或 `rb.py upgrade` 会补上", name)]
    m = re.search(r"\{.*\}", open(rp, encoding="utf-8").read())
    try:
        got = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        got = {}
    want = {"rev": data["meta"].get("rev", 0), "shell": shell_ver}
    if {k: got.get(k) for k in want} != want:
        return [tr("{0} 记的是 {1}，页面是 {2}：打开着的页面可能刷新得不对——`rb.py upgrade` 重写它", name, got or tr("（读不出）"), want)]
    return []


# ---------- 自检 ----------

def all_items(data):
    for ph in data.get("plan", []):
        for sp in ph.get("sprints", []):
            for it in sp.get("items", []):
                yield it
    for it in data.get("backlog", []):
        yield it


def attachables(data):
    """所有能挂附件的元素（画像 / 旅程 / 场景 / 能力 / 约束 / 设计 / 计划条目）。"""
    for coll in ATTACHABLE:
        for x in data.get(coll, []):
            if isinstance(x, dict):
                yield x
    for it in all_items(data):
        yield it


def att_ext(name):
    return name.rsplit(".", 1)[1].lower() if "." in name.rsplit("/", 1)[-1] else ""


def validate_attachments(x, E):
    a = x.get("attachments")
    if a is None:
        return
    w = x["id"]
    if not isinstance(a, list):
        E.append(tr("{0}：attachments 应为数组", w))
        return
    for n, at in enumerate(a, 1):
        ww = tr("{0} 的附件 {1}", w, n)
        if not isinstance(at, dict):
            E.append(tr("{0} 应为对象", ww))
            continue
        for k in ("file", "label"):
            v = at.get(k)
            if not isinstance(v, str) or not v.strip():
                E.append(tr("{0}：{1} 必填", ww, k))
        f = at.get("file")
        if not isinstance(f, str) or not f.strip():
            continue
        if att_ext(f) not in ATT_EXTS:
            E.append(tr("{0}：扩展名不允许（只能 {1}）", ww, ' / '.join(ATT_EXTS)))
        if ".." in f.split("/") or "\\" in f:
            E.append(tr("{0}：file 不得含 .. 或反斜杠", ww))
        if f.startswith("/") or re.match(r"^[A-Za-z]:", f):
            E.append(tr("{0}：file 不得以 / 或盘符开头", ww))
        if f.split("/")[0] != w:
            E.append(tr("{0}：file 第一段应是所属编号 {1}", ww, w))


@uses_lang(0)
def validate(data, raw=None):
    """返回 (错误, 提醒)。规则见 references/design.md D4。"""
    E, W = [], []
    if not isinstance(data, dict):
        return [tr("数据岛顶层应是一个对象")], W
    if "works" not in data:
        data = {**data, "works": []}  # 作品（st33）之前的文件：当空的
    if data.get("schema") != 1:
        E.append(tr("schema 应为 1，实为 {0!r}", data.get('schema')))
    meta = data.get("meta")
    if not isinstance(meta, dict) or not str(meta.get("name", "")).strip():
        E.append(tr("meta.name（项目名）必填"))
        meta = meta if isinstance(meta, dict) else {}
    if meta.get("kind", "other") not in KINDS:
        E.append(tr("meta.kind 应为 {0} 之一，实为 {1!r}", ' / '.join(KINDS), meta.get('kind')))
    if meta.get("lang", "zh") not in LANGS:
        E.append(tr("meta.lang 应为 zh / en 之一"))
    if meta.get("labels") is not None:  # 项目自己的叫法（可选，st50）
        if not isinstance(meta["labels"], dict):
            E.append(tr("meta.labels 应为 {{叫法键: 文字}}"))
        else:
            for k, v in meta["labels"].items():
                if k not in LABEL_KEYS:
                    E.append(tr("meta.labels 里的 {0} 不认识（可用：{1}）", k, ' / '.join(LABEL_KEYS)))
                elif not isinstance(v, str) or not v.strip() or len(v) > MAX_LABEL:
                    E.append(tr("meta.labels.{0} 应为 1–{1} 个字的文字", k, MAX_LABEL))
    for k in ["why"]:
        if not isinstance(data.get(k), dict):
            E.append(tr("{0} 应为对象（background / goals / nonGoals）", k))
    for k in list(PREFIX) + ["plan", "backlog"]:
        if not isinstance(data.get(k), list):
            E.append(tr("{0} 应为数组", k))
    if E:
        return E, W  # 骨架都不对，后面的检查没有意义

    ids = {}

    def reg(i, where):
        if not isinstance(i, str) or not i:
            E.append(tr("{0}：缺编号", where))
            return
        if i in ids:
            E.append(tr("编号 {0} 重复（{1} 与 {2}）", i, ids[i], where))
        ids[i] = where

    def need(obj, keys, where):
        for k in keys:
            v = obj.get(k)
            if v is None or (isinstance(v, str) and not v.strip()):
                E.append(tr("{0}：{1} 必填", where, k))

    def is_paras(v):
        return isinstance(v, list) and all(isinstance(x, str) for x in v)

    for k in ["background", "goals", "nonGoals"]:
        if not is_paras(data["why"].get(k, [])):
            E.append(tr("why.{0} 应为段落数组（每项一段文字）", k))

    for coll, pre in PREFIX.items():
        pat = re.compile("^" + pre + r"[1-9]\d*$")
        for n, x in enumerate(data[coll], 1):
            where = f"{coll}[{n}]"
            if not isinstance(x, dict):
                E.append(tr("{0} 应为对象", where))
                continue
            i = x.get("id")
            reg(i, where)
            if isinstance(i, str) and not pat.match(i):
                E.append(tr("{0}：编号 {1!r} 应形如 {2}1", where, i, pre))
    for n, ph in enumerate(data["plan"], 1):
        reg(ph.get("id"), f"plan[{n}]")
        need(ph, REQUIRED["phase"], tr("阶段 {0}", ph.get('id')))
        for m_, sp in enumerate(ph.get("sprints", []), 1):
            reg(sp.get("id"), f"plan[{n}].sprints[{m_}]")
            need(sp, REQUIRED["sprint"], tr("迭代 {0}", sp.get('id')))
        for x in [ph] + list(ph.get("sprints", [])):  # 收口回顾（st41）：可选，一段文字
            if "review" in x and not (isinstance(x["review"], str) and len(x["review"]) <= MAX_REVIEW):
                E.append(tr("{0}：review 应为一段文字（≤{1} 字）", x.get('id'), MAX_REVIEW))
            # 阶段 / 迭代的细节（st63）：目标 · 怎么算做完 · 备注，都可选
            for k in ("goal", "note"):
                if k in x and not (isinstance(x[k], str) and len(x[k]) <= MAX_REVIEW):
                    E.append(tr("{0}：{1} 应为一段文字（≤{2} 字）", x.get('id'), k, MAX_REVIEW))
            if "accept" in x and not (isinstance(x["accept"], list) and len(x["accept"]) <= MAX_SCOPE_ACCEPT and
                                      all(isinstance(t, str) and t.strip() and len(t) <= MAX_POINT for t in x["accept"])):
                E.append(tr("{0}：accept（怎么算做完）应为文字数组（最多 {1} 条，每条不超过 {2} 个字）", x.get('id'), MAX_SCOPE_ACCEPT, MAX_POINT))
    for it in all_items(data):
        i = it.get("id")
        reg(i, tr("条目 {0}", i))
        if not re.match(r"^(st|is)[1-9]\d*$", str(i)):
            E.append(tr("条目编号 {0!r} 应形如 st1（要做的事）或 is1（问题）", i))
    if E:
        return E, W

    def ref(v, allowed, where, field, extra=()):
        vals = v if isinstance(v, list) else [v]
        for t in vals:
            if t in extra:
                continue
            if t not in ids:
                E.append(tr("{0}：{1} 引用的 {2} 不存在", where, field, t))
            elif allowed and not any(t.startswith(a) for a in allowed):
                E.append(tr("{0}：{1} 只能引用 {2} 开头的编号，实为 {3}", where, field, '/'.join(allowed), t))

    for p in data["personas"]:
        need(p, REQUIRED["personas"], p["id"])
    for j in data["journeys"]:
        need(j, REQUIRED["journeys"], j["id"])
        ref(j.get("persona"), ["P"], j["id"], "persona")
        for s in j.get("steps", []):
            need(s, REQUIRED["steps"], tr("{0} 的步骤", j['id']))
    for s in data["scenarios"]:
        need(s, REQUIRED["scenarios"], s["id"])
        ref(s.get("persona"), ["P"], s["id"], "persona")
    for c in data["capabilities"]:
        need(c, REQUIRED["capabilities"], c["id"])
        ref(c.get("scenarios", []), ["S"], c["id"], "scenarios")
        if c.get("priority", "should") not in PRIORITIES:
            E.append(tr("{0}：priority 应为 must / should / could", c['id']))
    for r in data["requirements"]:
        need(r, REQUIRED["requirements"], r["id"])
        if r.get("group") not in REQ_GROUPS:
            E.append(tr("{0}：group 应为 {1} 之一", r['id'], ' / '.join(REQ_GROUPS)))
        if not is_paras(r.get("body", [])):
            E.append(tr("{0}：body 应为段落数组", r['id']))
    for d in data["design"]:
        need(d, REQUIRED["design"], d["id"])
        if d.get("group") not in DESIGN_GROUPS:
            E.append(tr("{0}：group 应为 概述 / 产品设计 / 技术设计 之一", d['id']))
        if d.get("group") == "技术设计" and not str(d.get("summary", "")).strip():
            E.append(tr("{0}「{1}」是技术节，必须有一句白话摘要（summary）", d['id'], d.get('title')))
        if not is_paras(d.get("body", [])):
            E.append(tr("{0}：body 应为段落数组", d['id']))
    imp = meta.get("impactFrom") or {}
    for it in all_items(data):
        w = it["id"]
        need(it, REQUIRED["item"], w)
        if it.get("status") not in STATUSES:
            E.append(tr("{0}：status 应为五态之一（{1}），实为 {2!r}", w, ' / '.join(STATUSES), it.get('status')))
        for k in ("startedAt", "closedAt"):
            if k in it and not (isinstance(it[k], str) and AT_RE.match(it[k])):
                E.append(tr("{0}：{1} 应为 UTC 时刻（形如 2026-11-27T16:12:00Z），实为 {2!r}", w, k, it[k]))
        if "due" in it and not is_date(it["due"]):
            E.append(tr("{0}：due（期限）应为日期（形如 2026-12-20），实为 {1!r}", w, it['due']))
        if "owner" in it and not (isinstance(it["owner"], str) and it["owner"].strip() and len(it["owner"]) <= MAX_OWNER):
            E.append(tr("{0}：owner（谁来办）应为 1–{1} 个字的文字", w, MAX_OWNER))
        if "waiting" in it:
            wt = it["waiting"]
            if not isinstance(wt, dict) or set(wt) - {"for", "until"}:
                E.append(tr("{0}：waiting 应为 {{for: 在等什么, until: 到哪天（可选）}}", w))
            else:
                if not (isinstance(wt.get("for"), str) and wt["for"].strip() and len(wt["for"]) <= MAX_WAIT):
                    E.append(tr("{0}：waiting.for（在等什么）应为 1–{1} 个字的文字", w, MAX_WAIT))
                if "until" in wt and not is_date(wt["until"]):
                    E.append(tr("{0}：waiting.until 应为日期（形如 2026-12-20），实为 {1!r}", w, wt['until']))
        ref(it.get("from", []), ["C", "R"], w, tr("from（源于）"))
        ref(it.get("design", []), ["D"], w, tr("design（设计）"))
        ref(it.get("impact", []), [], w, tr("impact（影响）"), extra=(NO_IMPACT,))
        num = int(w[2:])
        floor = imp.get("story" if w.startswith("st") else "issue")
        if it.get("status") == "closed" and isinstance(floor, int) and num > floor and not it.get("impact"):
            W.append(tr("{0}「{1}」已关闭，没写 impact（影响）—— 本次改写了哪些画像 / 场景 / 能力 / 需求 / 设计？一个都没改就写 [\"无\"]", w, it.get('title')))
    for x in attachables(data):
        validate_attachments(x, E)
    for f in data["feedback"]:
        need(f, REQUIRED["feedback"], f["id"])
        if f.get("target"):
            ref(f["target"], [], f["id"], "target", extra=tuple(WHY_TARGETS))
        if f.get("status", "open") not in FB_STATUSES:
            E.append(tr("{0}：status 应为 open / done", f['id']))
    for coll in ["personas", "scenarios", "capabilities", "requirements", "design"]:
        for x in data[coll]:
            t = x.get("title") or x.get("name") or ""
            if ITER_RE.search(t):
                W.append(tr("{0}「{1}」标题带迭代编号 —— 这些是「现在是什么」，按内容起名；迭代来由写在计划条目的 impact 里", x['id'], t))
    for w in data["works"]:
        need(w, REQUIRED["works"], w["id"])
        en = w.get("entry")
        if not isinstance(en, dict) or en.get("kind") not in WORK_KINDS:
            E.append(tr("{0}：entry 应为 {{kind, value}}，kind 是 {1} 之一", w['id'], ' / '.join(WORK_KINDS)))
        elif not isinstance(en.get("value"), str) or not en["value"].strip():
            E.append(tr("{0}：entry.value 必填（路径、网址或那段文字）", w['id']))
        elif en["kind"] == "url" and not re.match(r"^https?://", en["value"]):
            E.append(tr("{0}：网址入口要以 http:// 或 https:// 开头", w['id']))
        elif en["kind"] == "text" and len(en["value"]) > MAX_WORK_TEXT:
            E.append(tr("{0}：短文字入口超过 {1} 字——长的放进文件，入口改成 file", w['id'], MAX_WORK_TEXT))
        if w.get("state", "draft") not in WORK_STATES:
            E.append(tr("{0}：state 应为 {1} 之一", w['id'], ' / '.join(WORK_STATES)))
        if w.get("role", "final") not in WORK_ROLES:
            E.append(tr("{0}：role 应为 {1} 之一（成品 / 阶段版本 / 组成部分）", w['id'], ' / '.join(WORK_ROLES)))
        validate_versions(w, E)
        ref(w.get("from", []), ["C"], w["id"], tr("from（兑现哪些需求项）"))
        ref(w.get("design", []), ["D"], w["id"], tr("design（依据设计）"))
    if len(data["works"]) > BIG_WORKS:
        W.append(tr("作品有 {0} 件：多半记得太细了——按「会被单独拿去用 / 给人看」分件，总是一起用的算一件", len(data['works'])))
    for coll in TREE_COLLS:
        by = {x["id"]: x for x in data[coll]}
        for x in data[coll]:
            p = x.get("parent")
            if p is None:
                continue
            if p not in by:
                E.append(tr("{0}：parent（上级）应是同一类里存在的编号，实为 {1!r}", x['id'], p))
                continue
            depth, cur, seen = 1, x, {x["id"]}
            while cur.get("parent") in by:
                cur = by[cur["parent"]]
                if cur["id"] in seen:
                    E.append(tr("{0}：上级绕成了圈（{1}）", x['id'], ' → '.join(sorted(seen))))
                    break
                seen.add(cur["id"]); depth += 1
            else:
                if depth > MAX_DEPTH:
                    E.append(tr("{0}：层级超过 {1} 层——拆细到这里就够了，再细的放进正文", x['id'], MAX_DEPTH))
            if coll == "design" and by[p].get("group") != x.get("group"):
                E.append(tr("{0}：上级 {1} 在「{2}」，它在「{3}」——同一组里才能挂", x['id'], p, by[p].get('group'), x.get('group')))
    for coll in CERT_COLLS:
        for x in data[coll]:
            c = x.get("certainty", "settled")
            if c not in CERTAINTY:
                E.append(tr("{0}：certainty 应为 {1} 之一（待定 / 确定 / 存疑 / 已废弃）", x['id'], ' / '.join(CERTAINTY)))
            elif c == "retired" and not str(x.get("certaintyNote") or "").strip():
                E.append(tr("{0}：已废弃要写一句为什么（certaintyNote）", x['id']))
    for it in all_items(data):
        if "type" in it and it["type"] not in ITEM_TYPES.get(str(it["id"])[:2], []):
            E.append(tr("{0}：type 应为 {1} 之一，实为 {2!r}", it['id'], ' / '.join(ITEM_TYPES.get(str(it['id'])[:2], [])), it['type']))
    validate_prefs(data.get("prefs"), E)
    validate_log(data.get("log"), E)
    validate_sessions(data.get("sessions"), E)
    validate_requests(data.get("requests"), E)
    open_fb = [f["id"] for f in data["feedback"] if f.get("status", "open") == "open"]
    if open_fb:
        W.append(tr("有 {0} 条用户意见未处理：{1} —— 处理后把 status 改成 done 并写 reply", len(open_fb), ' '.join(open_fb[:8])))
    n_items = sum(1 for _ in all_items(data))
    if n_items > BIG_ITEMS:
        W.append(tr("计划已有 {0} 个条目：考虑升级到 minipm（看板 + CLI 校验）", n_items))
    if raw is not None and "</" in raw:
        E.append(tr("数据岛里出现了原样的 `</`，会截断 <script>（只能经 rb.py 写入，它会转义成 `<\\/`）"))
    return E, W


def empty_prefs():
    return {"level": "", "write": "", "advice": "", "open": "", "focus": [], "notes": [], "declined": []}


def weight_errors(w):
    if not isinstance(w, dict):
        return [tr("prefs.weight 应为 {{方面: must / light / skip}}")]
    out = []
    for k, v in w.items():
        if k not in PROFILES["create"]["weight"]:
            out.append(tr("prefs.weight 里的 {0} 不认识（可用：{1}）", k, ' / '.join(PROFILES['create']['weight'])))
        elif v not in WEIGHTS:
            out.append(tr("prefs.weight.{0} 应为 {1} 之一，实为 {2!r}", k, ' / '.join(WEIGHTS), v))
        elif k == "why" and v != "must":
            out.append(tr("prefs.weight.why 只能是 must——「为什么」是出发点，不能省"))
    return out


def validate_prefs(pr, E):
    """协作偏好（st22）：可以没有；有就得是这个形状（页面里的 validateData 同一套）。"""
    if pr is None:
        return
    if not isinstance(pr, dict):
        E.append(tr("prefs（协作偏好）应为对象"))
        return
    for k, vals in PREF_ENUMS.items():
        if pr.get(k, "") not in vals:
            E.append(tr("prefs.{0} 应为 {1} 或空，实为 {2!r}", k, ' / '.join(v for v in vals if v), pr.get(k)))
    for k in PREF_LISTS:
        v = pr.get(k, [])
        if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            E.append(tr("prefs.{0} 应为文字数组", k))
    if pr.get("weight") is not None:  # 逐个方面的详略（st60）
        E.extend(weight_errors(pr["weight"]))
    dec = pr.get("declined", [])
    if not isinstance(dec, list):
        E.append(tr("prefs.declined 应为数组"))
        return
    for n, x in enumerate(dec, 1):
        if not isinstance(x, dict) or not str(x.get("text", "")).strip():
            E.append(tr("prefs.declined[{0}]：text 必填（拒绝过的建议是什么）", n))


def prefs_text(pr, labels=None):
    """给人看的一串短句；空偏好返回 []。labels：这个项目的叫法（没给就用创作类的）。明说「标准」等于没说，不占一行（页面也不显示）。"""
    pr = pr or {}
    out = [tr(PREF_TEXT[k][pr[k]]) for k in PREF_ENUMS if pr.get(k) and (k, pr[k]) not in (("depth", "standard"), ("digest", "on"))]  # 明说的默认值不占行
    if isinstance(pr.get("weight"), dict) and pr["weight"]:
        lbl = labels or base_labels()
        wl = {"must": tr("认真做"), "light": tr("从简"), "skip": tr("不填")}
        out.append(tr("单独定的：{0}", tr("、").join(f"{lbl.get(k, k)}{wl.get(v, v)}" for k, v in pr["weight"].items())))
    if pr.get("focus"):
        out.append(tr("最在意：{0}", tr("、").join(pr["focus"])))
    out += pr.get("notes") or []
    if pr.get("declined"):
        out.append(tr("不要再提：{0}", tr("；").join(x.get("text", "") for x in pr["declined"])))
    return out


def shell_differs(text):
    """把数据岛换回占位后，和技能自带的外壳是不是逐字节相同。"""
    blank = lambda t: DATA_RE.sub(lambda m: m.group(1) + "{}" + m.group(3), t, count=1)
    return blank(text) != blank(read_shell())


SHELL_CHANGED = "页面外壳和技能自带的不一样（多半是云端空间 / 资料库存取时给页面加了标记，也可能被手改过）：数据没事，下一次写入会自动换回原样，或跑 `rb.py upgrade`"


def check_shell(text):
    """外壳完整性：把数据岛换回占位后应与技能自带的外壳逐字节相同（同版本）。返回 (错误, 提醒)。
    不一样不算错误（st59）：数据在数据岛里、照常能读；写入时自动换回原样。"""
    cur, mine = shell_version(read_shell()), shell_version(text)
    if not shell_differs(text):
        return [], []
    if mine < cur:
        return [], [tr("外壳是第 {0} 版，技能里已有第 {1} 版 —— `rb.py upgrade` 换新（数据原样保留）", mine, cur)]
    if mine > cur:
        return [], [tr("外壳是第 {0} 版，比本机技能里的第 {1} 版还新 —— 先更新本机的 roadbook 技能", mine, cur)]
    return [], [tr("外壳被改动过（第 {0} 版）：{1}", mine, tr(SHELL_CHANGED))]


def files_dir(path):
    """附件文件夹：项目文件名去掉 .html，加 .files（与页面里算的地址一致）。"""
    base = os.path.basename(path)
    stem = re.sub(r"(?i)\.html?$", "", base)
    return os.path.join(os.path.dirname(os.path.abspath(path)), stem + ".files")


def validate_versions(w, E):
    vs = w.get("versions")
    if vs is None:
        return
    if not isinstance(vs, list):
        E.append(tr("{0}：versions 应为数组", w['id']))
        return
    for n, v in enumerate(vs, 1):
        where = tr("{0} 的第 {1} 个版本", w['id'], n)
        if not isinstance(v, dict) or not str(v.get("label", "")).strip():
            E.append(tr("{0}：label 必填（这一版叫什么）", where))
            continue
        if not (isinstance(v.get("at"), str) and AT_RE.match(v["at"])):
            E.append(tr("{0}：at 应为 UTC 时刻（带 Z）", where))
        srcs = [k for k in ("text", "path", "ref") if str(v.get(k) or "").strip()]
        if len(srcs) != 1:
            E.append(tr("{0}：text / path / ref 三选一（当时的文字 / 快照副本 / 外部引用），实有 {1}", where, srcs or tr("无")))
        elif srcs[0] == "path":
            pth = v["path"]
            if ".." in pth.split("/") or "\\" in pth or pth.startswith("/") or not pth.startswith(w["id"] + "/"):
                E.append(tr("{0}：path 应在 {1}/ 下、不含 .. 或反斜杠", where, w['id']))


def snap_paths(data):
    """所有快照副本的登记路径（相对附件文件夹）：文件或整个文件夹。"""
    out = {}
    for w in data.get("works") or []:
        for v in w.get("versions") or []:
            if isinstance(v, dict) and v.get("path"):
                out[v["path"]] = w["id"]
    return out


@uses_lang(1)
def check_attachments(path, data):
    """登记 ↔ 磁盘：登记了没文件 = 错误；有文件没登记 = 提醒；体积超线 = 提醒。返回 (错误, 提醒)。"""
    E, W = [], []
    root = files_dir(path)
    reg = {}
    for x in attachables(data):
        for at in x.get("attachments") or []:
            reg[at["file"]] = x["id"]
    total = 0
    for f in sorted(reg):
        fp = os.path.join(root, *f.split("/"))
        if not os.path.isfile(fp):
            E.append(tr("{0} 登记的附件 {1} 在 {2}/ 里找不到文件", reg[f], f, os.path.basename(root)))
            continue
        sz = os.path.getsize(fp)
        total += sz
        if sz > MAX_ATT_BYTES:
            W.append(tr("附件 {0} 有 {1:.1f} MB，超过 {2} MB —— 手册要连文件夹一起发，建议压小", f, sz / 1048576, MAX_ATT_BYTES // 1048576))
    snaps = snap_paths(data)
    for sp_, wid in sorted(snaps.items()):
        if not os.path.exists(os.path.join(root, *sp_.split("/"))):
            E.append(tr("{0} 登记的历史版本 {1} 在 {2}/ 里找不到——`rb.py snapshot … --rm` 删掉这条记录，或把文件放回去", wid, sp_, os.path.basename(root)))
    if os.path.isdir(root):
        for dp, _, fns in os.walk(root):
            for fn in fns:
                rel = os.path.relpath(os.path.join(dp, fn), root).replace(os.sep, "/")
                if any(rel == sp_ or rel.startswith(sp_ + "/") for sp_ in snaps):
                    continue  # 快照副本里的文件（st42），不算孤儿
                if rel not in reg:
                    W.append(tr("{0}/{1} 没有登记（孤儿文件）—— 用 `rb.py attach add` 登记，或删掉", os.path.basename(root), rel))
    if total > MAX_ATT_TOTAL:
        W.append(tr("附件总量 {0:.1f} MB，超过 {1} MB —— 分享会很重", total / 1048576, MAX_ATT_TOTAL // 1048576))
    return E, W


# ---------- 命令 ----------

def new_data(name, kind, one_liner, lang="zh"):
    meta = {"name": name, "kind": kind, "oneLiner": one_liner, "rev": 0, "updated": today(), "impactFrom": {"story": 0, "issue": 0}}
    if lang != "zh":
        meta["lang"] = lang  # 缺省 zh 不写这个字段（保持旧文件的样子）
    return {
        "schema": 1,
        "meta": meta,
        "why": {"background": [], "goals": [], "nonGoals": []},
        "personas": [], "journeys": [], "scenarios": [], "capabilities": [],
        "requirements": [], "design": [], "plan": [], "backlog": [], "feedback": [],
        "prefs": empty_prefs(),
    }


def cmd_init(a):
    set_lang(a.lang)  # 新建的文件还读不到数据：按 --lang 说话（main 收尾时还原）
    if os.path.exists(a.file):
        fail(tr("{0} 已存在，不覆盖", a.file))
    if a.kind not in KINDS:
        fail(tr("--kind 应为 {0} 之一", ' / '.join(KINDS)))
    data = new_data(a.name, a.kind, a.one_liner or "", a.lang)
    data["meta"]["rev"] = 1
    data["log"] = [{"rev": 1, "date": today(), "at": now_utc(), "text": tr("新建手册")}]
    errs, _ = validate(data)
    assert not errs, errs
    os.makedirs(os.path.dirname(os.path.abspath(a.file)), exist_ok=True)
    with open(a.file, "w", encoding="utf-8") as f:
        f.write(render(read_shell(), data))
    write_rev(a.file, data, shell_version(read_shell()))
    print(tr("已新建 {0}（接着跑 `rb.py open {1}` 帮用户打开；打不开它会给出完整路径）。下一步：从「为什么」开始，只问一个问题（SKILL.md「每次被叫到时」第 0 条）", a.file, a.file))


def cmd_check(a):
    text, raw, data = load(a.file)
    E, W = validate(data, raw)
    se, sw = check_shell(text)
    E, W = E + se, W + sw
    if not E:
        ae, aw = check_attachments(a.file, data)
        E, W = E + ae, W + aw
        W += check_rev(a.file, data, shell_version(text))
        for w in data.get("works") or []:
            en = w.get("entry") or {}
            if en.get("kind") in ("file", "folder") and not os.path.exists(work_path(a.file, en.get("value", ""))):
                W.append(tr("{0}「{1}」的入口 {2} 找不到了——东西搬走了就改入口，不做了就把这件删掉", w['id'], w.get('title'), en.get('value')))
    for w in W:
        print(WARN + " " + w)
    for e in E:
        print(ERR + " " + e)
    n = {k: len(data.get(k, [])) for k in ["personas", "journeys", "scenarios", "capabilities", "requirements", "design"]}
    items = list(all_items(data)) if not E else []
    print((ERR if E else OK) + " " + tr("rev {0} · 画像 {1} · 旅程 {2} · 场景 {3} · 需求项 {4} · 约束 {5} · 设计 {6} · 条目 {7} · 错误 {8} · 提醒 {9}", data.get('meta', {}).get('rev'), n['personas'], n['journeys'], n['scenarios'], n['capabilities'], n['requirements'], n['design'], len(items), len(E), len(W)))
    sys.exit(1 if E else 0)


def next_id(data, coll):
    if coll == "backlog":
        nums = [int(it["id"][2:]) for it in all_items(data) if it["id"].startswith("st")]
        return "st%d" % (max(nums, default=0) + 1)
    pre = PREFIX[coll]
    nums = [int(x["id"][len(pre):]) for x in data.get(coll, [])]
    return "%s%d" % (pre, max(nums, default=0) + 1)


ADD_FIELDS = {  # 请求里允许的字段（多余的丢掉并提示，免得页面传来什么都收）
    "personas": ["name", "who", "frequency", "skill", "motivation", "pains"],
    "journeys": ["persona", "title", "steps"],
    "scenarios": ["persona", "title", "when", "want", "so"],
    "capabilities": ["title", "desc", "scenarios", "priority"],
    "requirements": ["group", "title", "body"],
    "design": ["group", "title", "summary", "body"],
    "backlog": ["title", "what", "from", "note"],
    "works": ["title", "entry", "how", "state", "role", "from", "design"],
}


def as_paras(v):
    """页面表单交来的多行文字 → 段落数组（每行一段）；已经是数组就原样。"""
    if isinstance(v, list):
        return [str(x) for x in v if str(x).strip()]
    return [ln.strip() for ln in str(v or "").splitlines() if ln.strip()]


@uses_lang(0)
def apply_request(data, req):
    """把请求单落进 data（就地改）。返回给人看的摘要行；不合法抛 ValueError。"""
    if not isinstance(req, dict) or not any(req.get(k) == "request" for k in REQ_KEYS) or req.get("v") != 1:
        raise ValueError(tr("不是 roadbook 请求单（应有 \"roadbook\": \"request\", \"v\": 1）"))
    ops = req.get("ops")
    if not isinstance(ops, list) or not ops:
        raise ValueError(tr("请求单里没有 ops"))
    out = []
    base = req.get("base_rev")
    if isinstance(base, int) and base < data["meta"].get("rev", 0):
        out.append(Warn(tr("提醒：请求单基于 rev {0}，文件已是 rev {1}（请求只做新增，照常落盘）", base, data['meta']['rev'])))
    # 请求的回执（st66）：页面给每一项一个 rid；办完记进 data["requests"]，页面据此把它从请求单里移走、列进历史。
    # 同一个 rid 再来一次（用户把同一张单子又交了一遍）→ 跳过，不重复写。
    handled = {x.get("rid") for x in data.get("requests") or [] if isinstance(x, dict) and x.get("rid")}
    starts, skipped = [], 0
    for n, op in enumerate(ops, 1):
        starts.append(len(out))
        if not isinstance(op, dict):
            raise ValueError(tr("第 {0} 个 op 应为对象", n))
        if op.get("rid") is not None and not (isinstance(op["rid"], str) and 0 < len(op["rid"]) <= MAX_RID):
            raise ValueError(tr("第 {0} 个 op：rid 应为不超过 {1} 个字符的文字", n, MAX_RID))
        if op.get("rid") in handled:
            out.append(Warn(tr("提醒：第 {0} 项已经处理过，跳过（同一张请求单交了两次）", n)))
            skipped += 1
            continue
        kind = op.get("op")
        if kind == "add" and op.get("to") == "why":
            field, text = op.get("field"), str(op.get("text", "")).strip()
            if field not in ("background", "goals", "nonGoals") or not text:
                raise ValueError(tr("第 {0} 个 op：补充「为什么」要有 field（background / goals / nonGoals）和 text", n))
            data["why"].setdefault(field, []).extend(as_paras(text))
            out.append(tr("补充为什么（{0}）：{1}", {"background": tr("背景"), "goals": tr("目标"), "nonGoals": tr("不做")}[field], text[:30]))
            continue
        if kind == "add":
            coll = op.get("to")
            if coll not in ADDABLE:
                raise ValueError(tr("第 {0} 个 op：to 应为 {1} 之一", n, ' / '.join(ADDABLE)))
            src = op.get("item") or {}
            item = {k: src[k] for k in ADD_FIELDS[coll] if k in src}
            dropped = sorted(set(src) - set(item))
            item = {"id": next_id(data, coll), **item}
            if coll in ("requirements", "design"):
                item["body"] = as_paras(item.get("body"))
                if coll == "design" and item.get("group") == "技术设计" and not str(item.get("summary", "")).strip():
                    raise ValueError(tr("第 {0} 个 op：技术设计要带一句白话摘要（summary）", n))
            if coll == "backlog":
                item.setdefault("status", "new")
                item.setdefault("note", "")
                item["note"] = (item["note"] + tr("；") if item["note"] else "") + tr("{0} 用户在页面上提出", today())
                data["backlog"].append(item)
            else:
                if coll == "capabilities":
                    item.setdefault("priority", "should")
                if coll == "works":
                    item.setdefault("state", "draft")
                data[coll].append(item)
            out.append(tr("新增 {0}：{1}（丢弃未知字段 {2}）", item['id'], item.get('title') or item.get('name'), dropped) if dropped
                       else tr("新增 {0}：{1}", item['id'], item.get('title') or item.get('name')))
        elif kind == "feedback":
            text = str(op.get("text", "")).strip()
            if not text:
                raise ValueError(tr("第 {0} 个 op：意见内容是空的", n))
            fid = next_id(data, "feedback")
            data["feedback"].append({"id": fid, "target": op.get("target") or "", "text": text,
                                     "date": today(), "status": "open", "reply": ""})
            out.append(tr("新增意见 {0}（针对 {1}）", fid, op['target']) if op.get("target") else tr("新增意见 {0}", fid))
        elif kind == "prefs":  # 用户在页面上改「我们怎么配合」：给了哪项就整项替换，没给的不动
            pr = data.setdefault("prefs", empty_prefs())
            changed = 0
            for k, vals in PREF_ENUMS.items():
                if k in op:
                    v = str(op[k] or "")
                    if v not in vals:
                        raise ValueError(tr("第 {0} 个 op：{1} 应为 {2} 或空", n, k, ' / '.join(x for x in vals if x)))
                    pr[k] = v; changed += 1
            if "weight" in op:  # 逐个方面的详略：整项替换
                bad = weight_errors(op["weight"])
                if bad:
                    raise ValueError(tr("第 {0} 个 op：{1}", n, tr("；").join(bad)))
                pr["weight"] = dict(op["weight"]); changed += 1
            for k in PREF_LISTS + ["declined"]:
                if k in op:
                    if not isinstance(op[k], list):
                        raise ValueError(tr("第 {0} 个 op：{1} 应为文字列表", n, k))
                    texts = [str(x).strip() for x in op[k] if str(x).strip()]
                    if k == "declined":  # 留着的沿用原来的日期，新加的记今天
                        old = {x.get("text"): x for x in pr.get("declined", []) if isinstance(x, dict)}
                        pr[k] = [old.get(t) or {"text": t, "date": today()} for t in texts]
                    else:
                        pr[k] = texts
                    changed += 1
            if not changed:
                raise ValueError(tr("第 {0} 个 op：协作偏好一项都没给", n))
            out.append(tr("改协作偏好：{0}", tr("；").join(prefs_text(pr, profile_of(data)["labels"])) or tr("（全部清空）")))
        else:
            raise ValueError(tr("第 {0} 个 op：不认识的 op {1!r}（只有 add / feedback / prefs）", n, kind))
    record_requests(data, ops, out, starts, skipped)
    return out


def record_requests(data, ops, out, starts, skipped):
    """把这次办了的每一项记成回执。out[starts[i]:starts[i+1]] 是第 i 项产生的摘要行。"""
    if skipped == len(ops):
        raise ValueError(tr("这张请求单里的每一项都已经处理过了，没有新的要写"))
    log = data.setdefault("requests", [])
    rev_next, now = int(data["meta"].get("rev", 0)) + 1, now_utc()
    for i, op in enumerate(ops):
        lines = [ln for ln in out[starts[i]:(starts[i + 1] if i + 1 < len(starts) else len(out))] if not isinstance(ln, Warn)]
        if not lines:
            continue  # 跳过的那一项
        rec = {"at": now, "rev": rev_next, "op": str(op.get("op", "")), "text": tr("；").join(lines)[:MAX_REQ_TEXT]}
        if op.get("rid"):
            rec["rid"] = op["rid"]
        log.append(rec)
    del log[:-MAX_REQUESTS]


def validate_requests(rs, E):
    """请求的回执（可选；页面里的 validateData 同一套）。"""
    if rs is None:
        return
    if not isinstance(rs, list):
        E.append(tr("requests（请求的回执）应为数组"))
        return
    for n, x in enumerate(rs, 1):
        if not isinstance(x, dict) or not (isinstance(x.get("text"), str) and x["text"].strip() and len(x["text"]) <= MAX_REQ_TEXT):
            E.append(tr("requests[{0}]：text 必填（办了什么，不超过 {1} 个字）", n, MAX_REQ_TEXT))
            continue
        if not (isinstance(x.get("at"), str) and AT_RE.match(x["at"])):
            E.append(tr("requests[{0}]：at 应为 UTC 时刻（形如 2026-11-27T16:12:00Z）", n))
        if not isinstance(x.get("rev"), int):
            E.append(tr("requests[{0}]：rev 应为整数", n))
        if "rid" in x and not (isinstance(x["rid"], str) and 0 < len(x["rid"]) <= MAX_RID):
            E.append(tr("requests[{0}]：rid 应为不超过 {1} 个字符的文字", n, MAX_RID))


MAX_RID = 40
MAX_REQ_TEXT = 300
MAX_REQUESTS = 300  # 回执只留最近这么多条


def read_json_arg(arg):
    try:
        txt = sys.stdin.read() if arg == "-" else open(arg, encoding="utf-8").read()
        return json.loads(txt)
    except (OSError, json.JSONDecodeError) as e:
        fail(tr("读不了请求 / 补丁：{0}", e))


def cmd_apply(a):
    _, _, data = load(a.file)
    req = read_json_arg(a.request)
    try:
        lines = apply_request(data, req)
    except ValueError as e:
        fail(tr("{0} —— 文件一个字节都没改", e), 1)
    write(a.file, data, tr("页面请求单：{0}", tr("；").join(ln for ln in lines if not isinstance(ln, Warn))))
    for ln in lines:
        print(ln)
    print(OK + " " + tr("已写入 rev {0}。新增的画像 / 场景 / 能力是用户的原话：读一遍，需要时和用户确认后再润色", data['meta']['rev']))


@uses_lang(0)
def set_patch(data, patch):
    """agent 改内容的唯一入口。补丁 = {"set": [[路径, 值], ...], "remove": [路径, ...]}。
    路径是点号分隔：集合用编号定位（"design.D3.summary"、"plan.ph1.sprints.sp1.items.st2.status"），
    对象用键名（"why.goals"、"meta.oneLiner"）；新增一项用 "集合.+"（如 "design.+"，值里自带 id）。"""
    def walk(path, create_last=False):
        parts = path.split(".")
        cur = data
        for i, p in enumerate(parts[:-1]):
            if isinstance(cur, list):
                hit = [x for x in cur if isinstance(x, dict) and x.get("id") == p]
                if not hit:
                    raise ValueError(tr("路径 {0}：找不到编号 {1}", path, p))
                cur = hit[0]
            elif isinstance(cur, dict):
                if p not in cur:
                    raise ValueError(tr("路径 {0}：没有 {1}", path, p))
                cur = cur[p]
            else:
                raise ValueError(tr("路径 {0}：{1} 不是对象或数组", path, '.'.join(parts[:i + 1])))
        return cur, parts[-1]

    for pair in patch.get("set", []):
        if not (isinstance(pair, list) and len(pair) == 2):
            raise ValueError(tr("set 的每项应为 [路径, 值]：{0!r}", pair))
        path, val = pair
        cur, last = walk(path)
        if isinstance(cur, list):
            if last == "+":
                if not isinstance(val, dict) or not val.get("id"):
                    raise ValueError(tr("{0}：新增项要带 id", path))
                cur.append(val)
            else:
                hit = [k for k, x in enumerate(cur) if isinstance(x, dict) and x.get("id") == last]
                if not hit:
                    raise ValueError(tr("路径 {0}：找不到编号 {1}", path, last))
                cur[hit[0]] = val
        elif isinstance(cur, dict):
            cur[last] = val
        else:
            raise ValueError(tr("路径 {0}：父级不是对象或数组", path))
    for path in patch.get("remove", []):
        cur, last = walk(path)
        if isinstance(cur, list):
            before = len(cur)
            cur[:] = [x for x in cur if not (isinstance(x, dict) and x.get("id") == last)]
            if len(cur) == before:
                raise ValueError(tr("remove {0}：找不到编号 {1}", path, last))
        elif isinstance(cur, dict) and last in cur:
            del cur[last]
        else:
            raise ValueError(tr("remove {0}：没有这一项", path))


def cmd_set(a):
    _, _, data = load(a.file)
    patch = read_json_arg(a.patch)
    paths = [p[0] for p in patch.get("set", []) if isinstance(p, list) and p] + list(patch.get("remove", []))
    if any(str(p) == "log" or str(p).startswith("log.") for p in paths):
        fail(tr("修改记录（log）只由 rb.py 追加，不能用 set 改 —— 文件一个字节都没改"), 1)
    if "prefs" not in data and any(str(p).startswith("prefs.") for p in paths):
        data["prefs"] = empty_prefs()  # 老文件没有这一块：第一次记偏好时补上
    if any(str(p) == "requests" or str(p).startswith("requests.") for p in paths):
        fail(tr("请求的回执（requests）只由 `rb.py apply` 记，不能用 set 改 —— 文件一个字节都没改"), 1)
    if any(str(p) == "sessions" or str(p).startswith("sessions.") for p in paths):
        fail(tr("会话摘要（sessions）用 `rb.py note` 记，不用 set 改 —— 文件一个字节都没改"), 1)
    try:
        set_patch(data, patch)
        said = note_apply(data, a)  # 顺带一笔会话摘要（--decide / --did / --open），和这次改动一起写
    except ValueError as e:
        fail(tr("{0} —— 文件一个字节都没改", e), 1)
    write(a.file, data, a.msg or describe_patch(patch, profile_of(data)["labels"]))
    if said:
        print(OK + " " + tr("已记进会话摘要 {0}", said))
    _, W = validate(data)
    for w in W:
        print(WARN + " " + w)
    print(OK + " " + tr("已写入 rev {0}", data['meta']['rev']))


def clean_label(s):
    return LABEL_BAD.sub("", s).strip()


def find_attachable(data, id_):
    for x in attachables(data):
        if x.get("id") == id_:
            return x
    return None


def cmd_attach_add(a):
    _, _, data = load(a.file)
    x = find_attachable(data, a.id)
    if x is None:
        fail(tr("找不到可挂附件的编号 {0}（画像 / 旅程 / 场景 / 需求项 / 约束 / 设计 / 计划条目才能挂）—— 什么都没写", a.id), 1)
    src = a.source
    if not os.path.isfile(src):
        fail(tr("源文件 {0} 不存在 —— 什么都没写", src), 1)
    base = os.path.basename(src)
    stem, ext = os.path.splitext(base)
    ext = ext.lstrip(".").lower()
    if ext not in ATT_EXTS:
        fail(tr("扩展名 .{0} 不允许（只能 {1}）—— 什么都没写", ext, ' / '.join(ATT_EXTS)), 1)
    label = clean_label(a.label if a.label is not None else stem)
    if not label:
        fail(tr("标签清洗后是空的 —— 什么都没写"), 1)
    root = files_dir(a.file)
    folder = os.path.join(root, a.id)
    nums = [0]
    for at in x.get("attachments") or []:
        m = re.match(r"^(\d+)\.", at["file"].split("/")[-1])
        if m:
            nums.append(int(m.group(1)))
    if os.path.isdir(folder):
        for fn in os.listdir(folder):
            m = re.match(r"^(\d+)\.", fn)
            if m:
                nums.append(int(m.group(1)))
    name = f"{max(nums) + 1}.{label}.{ext}"
    x.setdefault("attachments", []).append({"file": f"{a.id}/{name}", "label": label})
    errs, _ = validate(data)  # 先自检：不过就连文件都不拷
    if errs:
        for e in errs:
            print(ERR + " " + e, file=sys.stderr)
        fail(tr("写入前自检不过，什么都没写（文件也没拷）"), 1)
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, name)
    shutil.copyfile(src, dest)
    try:
        write(a.file, data, tr("给 {0} 挂附件「{1}」", a.id, label))
    except SystemExit:
        os.remove(dest)
        raise
    print(OK + " " + tr("已挂到 {0}：{1}/{2}/{3}（rev {4}）。分享手册时要把 {5}/ 文件夹一起发", a.id, os.path.basename(root), a.id, name, data['meta']['rev'], os.path.basename(root)))


def cmd_attach_rm(a):
    _, _, data = load(a.file)
    x = find_attachable(data, a.id)
    if x is None:
        fail(tr("找不到编号 {0} —— 什么都没写", a.id), 1)
    want = a.name if "/" in a.name else f"{a.id}/{a.name}"
    hit = [at for at in x.get("attachments") or [] if at["file"] == want]
    if not hit:
        fail(tr("{0} 没有登记 {1}（`rb.py attach ls` 看有哪些）—— 什么都没写", a.id, a.name), 1)
    x["attachments"] = [at for at in x["attachments"] if at["file"] != want]
    if not x["attachments"]:
        del x["attachments"]
    write(a.file, data, tr("去掉 {0} 的附件 {1}", a.id, want.split('/')[-1]))
    fp = os.path.join(files_dir(a.file), *want.split("/"))
    if os.path.isfile(fp):
        os.remove(fp)
        try:
            os.rmdir(os.path.dirname(fp))  # 空了才删
        except OSError:
            pass
    print(OK + " " + tr("已删除 {0}（登记与文件）", want))


def cmd_attach_ls(a):
    _, _, data = load(a.file)
    root = files_dir(a.file)
    n = 0
    for x in attachables(data):
        for at in x.get("attachments") or []:
            fp = os.path.join(root, *at["file"].split("/"))
            sz = f"{os.path.getsize(fp) / 1024:.1f} KB" if os.path.isfile(fp) else tr("文件缺失")
            print(tr("{0}  {1}  「{2}」  {3}", x['id'], at['file'], at['label'], sz))
            n += 1
    print(tr("共 {0} 个附件（文件夹 {1}/）", n, os.path.basename(root)))


def find_node(d, id_):
    """按编号找任何一条（画像 … 设计、意见、阶段、迭代、条目）；`why` 返回整个「为什么」。"""
    if id_ == "why" or id_.startswith("why."):
        return d["why"] if id_ == "why" else {id_: d["why"].get(id_[4:], [])}
    if id_ == "prefs":
        return d.get("prefs") or empty_prefs()
    for coll in PREFIX:
        for x in d.get(coll, []):
            if x.get("id") == id_:
                return x
    for ph in d["plan"]:
        if ph.get("id") == id_:
            return ph
        for sp in ph.get("sprints", []):
            if sp.get("id") == id_:
                return sp
    for it in all_items(d):
        if it.get("id") == id_:
            return it
    return None


def cmd_show(a):
    a.id = resolve_num(load(a.file)[2], a.id)  # 「2.1」这样的层级序号按当前位置换成编号
    _, _, d = load(a.file)
    x = find_node(d, a.id)
    if x is None:
        fail(tr("找不到编号 {0}（`outline` 列出全部编号）", a.id))
    print(json.dumps(x, ensure_ascii=False, indent=1))


def cmd_upgrade(a):
    text, _, data = load(a.file)
    mine = shell_version(text)
    if mine > shell_version(read_shell()):
        fail(tr("这个文件的外壳是第 {0} 版，比本机技能里的第 {1} 版还新 —— 不降级；先更新本机的 roadbook 技能", mine, shell_version(read_shell())), 1)
    errs, _ = validate(data)
    if errs:
        for e in errs:
            print(ERR + " " + e, file=sys.stderr)
        fail(tr("数据自检不过，先修数据再升级外壳"), 1)
    with open(a.file, "w", encoding="utf-8") as f:
        f.write(render(read_shell(), data))
    write_rev(a.file, data, shell_version(read_shell()))
    news = shell_news(mine, shell_version(read_shell())) if mine < shell_version(read_shell()) else ""
    print(OK + " " + (tr("外壳已换成第 {0} 版，数据原样保留（rev {1}）。新增了：{2}", shell_version(read_shell()), data['meta']['rev'], news) if news
                      else tr("外壳已换成第 {0} 版，数据原样保留（rev {1}）", shell_version(read_shell()), data['meta']['rev'])))


def paras(v):
    return " / ".join(v) if isinstance(v, list) else str(v or "")


# ---------- 帮用户打开页面（st25） ----------

def can_open_here(env=None, platform=None):
    """这台机器的屏幕在不在用户面前：返回 (能不能打开, 打不开的原因)。拿不准就当打不开——宁可多说一句路径，也不弹到别处去。"""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if env.get("SSH_CONNECTION") or env.get("SSH_CLIENT") or env.get("SSH_TTY"):
        return False, tr("这是经 SSH 连过来的会话，浏览器会开在远程那台机器上，你看不见")
    if platform.startswith("win") or platform == "darwin":
        return True, ""
    if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
        return True, ""
    return False, tr("这台机器没有图形界面")


def open_target(target, is_url=False):
    """有桌面就打开（网址 / 文件 / 文件夹）；返回 (打开了没有, 打不开的原因)。"""
    ok, why = can_open_here()
    if not ok:
        return False, why
    if os.environ.get("RB_OPEN_DRYRUN"):
        print(tr("已打开（空跑）：{0}", target))
        return True, ""
    try:
        if is_url or target.lower().endswith((".html", ".htm")):
            import webbrowser
            uri = target if is_url else pathlib.Path(target).as_uri()
            return (True, "") if webbrowser.open(uri) else (False, tr("系统没找到默认浏览器"))
        if sys.platform.startswith("win"):
            os.startfile(target)  # noqa: S606 —— 用户自己的文件，交给系统默认程序
        else:
            import subprocess
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, tr("打开失败（{0}）", e)


def open_work(a, d, w):
    en = w.get("entry") or {}
    kind, val = en.get("kind"), str(en.get("value") or "")
    if kind == "text":
        print(tr("{0} 的入口是一段文字，直接给用户（让他复制）：\n{1}", w['id'], val))
        return
    if kind == "url":
        ok, why = open_target(val, is_url=True)
        print(tr("已打开 {0}：{1}", w['id'], val) if ok and not os.environ.get("RB_OPEN_DRYRUN") else ("" if ok else tr("没有打开：{0}。网址：{1}", why, val)))
        return
    fp = work_path(a.file, val)
    if not os.path.exists(fp):
        print(tr("没有打开：{0} 的入口找不到了：{1}", w['id'], fp))
        return
    ok, why = open_target(fp)
    if ok:
        if not os.environ.get("RB_OPEN_DRYRUN"):
            print(tr("已打开 {0}：{1}", w['id'], fp))
        return
    print(tr("没有打开：{0}。请用户在自己能看到的电脑上打开：{1}（文件要是同步到了他的电脑上，到对应的文件夹里找）", why, fp))


def cmd_open(a):
    _, _, d = load(a.file)  # 文件得在、读得出
    if a.id:
        w = next((x for x in d.get("works") or [] if x.get("id") == a.id), None)
        if w is None:
            fail(tr("找不到作品 {0}（`outline` 列出全部作品）", a.id), 1)
        open_work(a, d, w)
        return
    path = os.path.abspath(a.file)
    if ((d.get("prefs") or {}).get("open") == "never") and not a.force:
        print(tr("没有打开：协作偏好写着「别帮我打开页面」。路径：{0}", path))
        return
    ok, why = can_open_here()
    if ok:
        uri = pathlib.Path(path).as_uri()
        if os.environ.get("RB_OPEN_DRYRUN"):  # 测试用：只说会打开什么，不真的弹浏览器
            print(tr("已打开（空跑）：{0}", uri))
            return
        try:
            import webbrowser
            ok = webbrowser.open(uri)
        except Exception as e:  # noqa: BLE001 —— 打不开不算错，给路径
            ok, why = False, tr("打开浏览器失败（{0}）", e)
        if ok:
            print(tr("已用默认浏览器打开：{0}", path))
            return
        why = why or tr("系统没找到默认浏览器")
    print(tr("没有打开：{0}。请用户在自己能看到的电脑上双击这个文件：{1}（文件要是同步到了他的电脑上，到对应的文件夹里找同名文件）", why, path))


def scan_size(fp):
    if os.path.isfile(fp):
        return 1, os.path.getsize(fp)
    n, size = 0, 0
    for dp, dns, fns in os.walk(fp):
        dns[:] = [x for x in dns if x not in SKIP_DIRS and not x.startswith(".")]
        for fn in fns:
            if fn.startswith("."):
                continue
            n += 1
            try:
                size += os.path.getsize(os.path.join(dp, fn))
            except OSError:
                pass
            if n > MAX_SNAP_FILES:
                return n, size
    return n, size


def cmd_snapshot(a):
    _, _, data = load(a.file)
    w = next((x for x in data.get("works") or [] if x.get("id") == a.id), None)
    if w is None:
        fail(tr("找不到作品 {0}（`outline` 列出全部作品）—— 什么都没写", a.id), 1)
    vs = w.setdefault("versions", [])
    root = files_dir(a.file)
    if a.rm:
        if not (1 <= a.rm <= len(vs)):
            fail(tr("{0} 没有第 {1} 个版本（现有 {2} 个）—— 什么都没写", a.id, a.rm, len(vs)), 1)
        v = vs.pop(a.rm - 1)
        if not vs:
            del w["versions"]
        write(a.file, data, tr("去掉 {0} 的历史版本「{1}」", a.id, v.get('label')))
        if v.get("path"):
            fp = os.path.join(root, *v["path"].split("/"))
            snap_dir = os.path.dirname(fp)  # <手册>.files/W2/v1-标签/：只删 rb.py 自己建的快照文件夹
            if os.path.basename(snap_dir).startswith("v") and os.path.basename(os.path.dirname(snap_dir)) == a.id:
                shutil.rmtree(snap_dir, ignore_errors=True)
        print(OK + " " + tr("已删 {0} 的历史版本「{1}」（rev {2}）", a.id, v.get('label'), data['meta']['rev']))
        return
    label = clean_label(a.label or "")
    if not label:
        fail(tr("要给这一版起个名字：--label 试用版1 —— 什么都没写"), 1)
    en = w.get("entry") or {}
    kind, val = en.get("kind"), str(en.get("value") or "")
    v = {"label": label, "at": now_utc()}
    if a.note:
        v["note"] = a.note
    copy_from = None
    if a.ref:
        v["ref"] = a.ref
    elif kind == "text":
        v["text"] = val
    elif kind == "url":
        fail(tr("网址入口没法存下网页本身：给一个带版本的地址（--ref https://…/v1），或用 `rb.py attach add` 给这件作品挂一张截图 —— 什么都没写"), 1)
    else:
        src = work_path(a.file, val)
        if not os.path.exists(src):
            fail(tr("{0} 的入口找不到了：{1} —— 什么都没写", a.id, src), 1)
        n, size = scan_size(src)
        if n > MAX_SNAP_FILES or size > MAX_SNAP_BYTES:
            args = (a.id, n, size / 1048576, MAX_SNAP_FILES, MAX_SNAP_BYTES // 1048576)
            fail(tr("{0} 太大了（超过 {1} 个文件，{2:.1f} MB），不复制快照（上限 {3} 个文件 / {4} MB）。项目用 git 的话记下当时的提交：--ref \"git:$(git rev-parse --short HEAD)\"；不用 git 就先打个压缩包另存，再用 --ref 写它在哪 —— 什么都没写", *args) if n > MAX_SNAP_FILES else
                 tr("{0} 太大了（{1} 个文件，{2:.1f} MB），不复制快照（上限 {3} 个文件 / {4} MB）。项目用 git 的话记下当时的提交：--ref \"git:$(git rev-parse --short HEAD)\"；不用 git 就先打个压缩包另存，再用 --ref 写它在哪 —— 什么都没写", *args), 1)
        folder = f"v{len(vs) + 1}-{label}"
        v["path"] = f"{a.id}/{folder}/{os.path.basename(os.path.normpath(src))}"
        v["summary"] = work_summary(a.file, en)
        copy_from = src
    vs.append(v)
    dest = os.path.join(root, *v["path"].split("/")) if copy_from else None
    if dest:
        if os.path.exists(dest):
            fail(tr("快照位置已有东西：{0} —— 什么都没写", dest), 1)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        ign = shutil.ignore_patterns(".*", *SKIP_DIRS)
        shutil.copytree(copy_from, dest, ignore=ign) if os.path.isdir(copy_from) else shutil.copyfile(copy_from, dest)
    try:
        write(a.file, data, tr("给 {0} 留了一个版本「{1}」", a.id, label))
    except SystemExit:
        if dest:
            shutil.rmtree(os.path.dirname(dest), ignore_errors=True)
        raise
    where = tr("：{0}/{1}", os.path.basename(root), v['path']) if dest else (tr("（存了当时的文字）") if "text" in v else tr("（引用 {0}）", v['ref']))
    print(OK + " " + (tr("已给 {0} 留了第 {1} 个版本「{2}」{3}（rev {4}）。分享手册时连 {5}/ 一起发才看得到旧版本", a.id, len(vs), label, where, data['meta']['rev'], os.path.basename(root)) if dest
                      else tr("已给 {0} 留了第 {1} 个版本「{2}」{3}（rev {4}）", a.id, len(vs), label, where, data['meta']['rev'])))


def cert_tag(x):
    c = x.get("certainty", "settled")
    return "" if c == "settled" else tr("〔{0}〕", trl(CERTAINTY_LABEL, c))


def item_extra(it):
    """大纲里条目的期限 / 负责人 / 等待（st51）。"""
    bits = ([tr("到期 {0}", it['due'])] if it.get("due") else []) + ([it["owner"]] if it.get("owner") else [])
    if is_waiting(it):
        wt = it["waiting"]
        bits.append(tr("在等：{0}（到 {1}）", wt.get("for", ""), wt["until"]) if wt.get("until") else tr("在等：{0}", wt.get("for", "")))
    return tr("〔{0}〕", " · ".join(bits)) if bits else ""


def tr_enum(v):
    """数据枚举的原值（设计 / 约束的分组名）打印给人看时翻译；不是已知枚举的原样。"""
    return tr(v) if isinstance(v, str) and v in ENUM_VALUES else v


def cmd_outline(a):
    _, _, d = load(a.file)
    m = d["meta"]
    L = profile_of(d)["labels"]
    tl = {"biz": L["t_biz"], "tech": L["t_tech"], "pm": L["t_pm"]}
    pno_, sno_ = {ph["id"]: i for i, ph in enumerate(d["plan"], 1)}, sprint_nums(d)
    print(tr("# {0}（{1}，rev {2}，{3}）— {4}", m.get('name'), m.get('kind'), m.get('rev'), m.get('updated'), m.get('oneLiner', '')))
    for k, lbl in [("background", tr("背景")), ("goals", tr("目标")), ("nonGoals", tr("不做"))]:
        if d["why"].get(k):
            print(tr("{0}：{1}", lbl, paras(d['why'][k])))
    for p in d["personas"]:
        print(tr("{0} {1}{2} {3}：{4}；卡点：{5}", p['id'], L['personas'], cert_tag(p), p.get('name'), p.get('who'), paras(p.get('pains', []))))
    for j in d["journeys"]:
        print(tr("{0} {1}{2}（{3}）{4}：", j['id'], L['journeys'], cert_tag(j), j.get('persona'), j.get('title')) + " → ".join(s.get("stage", "") for s in j.get("steps", [])))
    for s in d["scenarios"]:
        print(tr("{0} {1}{2}（{3}）当{4}，我想{5}", s['id'], L['scenarios'], cert_tag(s), s.get('persona'), s.get('when'), s.get('want')) + (tr("，以便{0}", s['so']) if s.get("so") else ""))
    for c in d["capabilities"]:
        print(f"{c['id']} {L['cap']}{cert_tag(c)} [{c.get('priority', 'should')}] {c.get('title')} ← {' '.join(c.get('scenarios', []))}")
    for r in d["requirements"]:
        print(f"{r['id']} {L['requirements']}{cert_tag(r)} [{tr_enum(r.get('group'))}] {r.get('title')}")
    for x in d["design"]:
        print(f"{x['id']} {L['design']}{cert_tag(x)} [{tr_enum(x.get('group'))}] {x.get('title')}" + (f" —— {x['summary']}" if x.get("summary") else ""))
    for w in d.get("works") or []:
        en = w.get("entry") or {}
        print(tr("{0} {1} [{2} · {3}] {4} —— {5}：{6}", w['id'], L['works'], trl(WORK_ROLE_LABEL, w.get('role', 'final')), trl(WORK_STATE_LABEL, w.get('state', 'draft')), w.get('title'), en.get('kind'), str(en.get('value', ''))[:60])
              + (tr("（{0}）", summary_text(w.get('summary'))) if summary_text(w.get("summary")) else ""))
    for ph in d["plan"]:
        print(tr("{0} 阶段 {1} {2}", ph['id'], pno_[ph['id']], ph.get('title')) + (" —— " + tr("目标：{0}", ph['goal']) if ph.get("goal") else "") + (tr("（已写回顾）") if ph.get("review") else ""))
        for sp in ph.get("sprints", []):
            print("  " + tr("{0} 迭代 {1} {2}", sp['id'], sno_[sp['id']], sp.get('title')) + (" —— " + tr("目标：{0}", sp['goal']) if sp.get("goal") else "") + (tr("（已写回顾）") if sp.get("review") else ""))
            for it in sp.get("items", []):
                print(f"    {it['id']} ({it.get('status')}{'·' + (tl.get(it['type']) or trl(ITEM_TYPE_LABEL, it['type'])) if it.get('type') else ''}) {it.get('title')}" + item_extra(it))
    if d["backlog"]:
        print(tr("Backlog：{0}", tr("；").join(f"{it['id']} ({it.get('status')}) {it.get('title')}" for it in d["backlog"])))
    for f in d["feedback"]:
        if f.get("status", "open") == "open":
            print(tr("{0} 意见（{1}）：{2}", f['id'], f.get('target') or tr("整体"), f.get('text')))


# ---------- 导航：状态 · 断点 · 下一步（design D8；外壳里的 computeStatus 是同一套规则，有对照测试） ----------

ASPECTS = [("why", "为什么"), ("personas", "画像"), ("journeys", "旅程"), ("scenarios", "场景"),
           ("capabilities", "需求"), ("requirements", "约束"), ("design", "设计"), ("works", "作品"), ("plan", "计划")]
PREFIX_ASPECT = {"P": "personas", "J": "journeys", "S": "scenarios", "C": "capabilities", "R": "requirements", "D": "design", "W": "works"}
# 作品（st34）：蓝图环上的第八珠，但不算进「搭蓝图 n / 7」、也不参与「上游先补空」——起步期还没有东西可做


def active_sprint(d):
    sps = [sp for ph in d.get("plan", []) for sp in ph.get("sprints", [])]
    for sp in sps:
        if any(it.get("status") == "in-progress" for it in sp.get("items", [])):
            return sp
    for sp in sps:
        if any(it.get("status") not in ("closed", "skipped") for it in sp.get("items", [])):
            return sp
    return None


def aspect_of(ref):
    if isinstance(ref, str) and ref.startswith("why."):
        return "why"
    return PREFIX_ASPECT.get(str(ref)[:1]) if ref else None


def tree_cov(nodes, linked):
    """覆盖（st45）：自己或任一上级被连到；或有子条目且子条目全被覆盖。页面 treeCov 同一套。"""
    by = {x["id"]: x for x in nodes}
    kids = {}
    for x in nodes:
        if x.get("parent") in by:
            kids.setdefault(x["parent"], []).append(x["id"])
    memo = {}

    def up(i):
        cur, hops = by.get(i), 0
        while cur is not None and hops <= MAX_DEPTH + 1:
            if cur["id"] in linked:
                return True
            cur, hops = by.get(cur.get("parent")), hops + 1
        return i in linked

    def cov(i, depth=0):
        if i not in memo:
            memo[i] = up(i) or (bool(kids.get(i)) and depth <= MAX_DEPTH and all(cov(k, depth + 1) for k in kids[i]))
        return memo[i]

    def below(i, depth=0):
        out = [i]
        if depth <= MAX_DEPTH:
            for k in kids.get(i, []):
                out += below(k, depth + 1)
        return out
    return cov, below


def live_view(d):
    """已废弃的蓝图条目不参与状态计算（st44）：浅拷贝一份、把它们滤掉。页面 computeStatus 同一套。"""
    if not any(x.get("certainty") == "retired" for c in CERT_COLLS for x in d.get(c) or []):
        return d
    v = dict(d)
    for c in CERT_COLLS:
        v[c] = [x for x in d.get(c) or [] if x.get("certainty") != "retired"]
    return v


@uses_lang(0)
def status_data(d, today_=None):
    d = live_view(d)
    tdy = today_ or today()
    """纯函数：各方面 空 / 有 / 需回看、断点、需要关注的、本轮在动的方面、建议的下一步。只看数据，不碰文件。"""
    items = list(all_items(d))
    why = d.get("why") or {}
    count = {"why": len(why.get("background") or []) + len(why.get("goals") or []), "plan": len(items)}
    for k, _ in ASPECTS[1:-1]:
        count[k] = len(d.get(k) or [])
    gaps = {k: [] for k, _ in ASPECTS}
    for p in d["personas"]:
        if not any(s.get("persona") == p["id"] for s in d["scenarios"]):
            gaps["scenarios"].append({"code": "persona_no_scenario", "id": p["id"]})
    covered = {s for c in d["capabilities"] for s in (c.get("scenarios") or [])}
    for s in d["scenarios"]:
        if s["id"] not in covered:
            gaps["capabilities"].append({"code": "scenario_uncovered", "id": s["id"]})
    planned = {f for it in items for f in (it.get("from") or [])}
    plan_cov, cap_below = tree_cov(d["capabilities"], planned)
    for c in d["capabilities"]:
        if (c.get("priority") or "should") == "must" and not plan_cov(c["id"]):
            gaps["plan"].append({"code": "must_unplanned", "id": c["id"]})
    delivered = {c for w in d.get("works") or [] for c in (w.get("from") or [])}
    work_cov, _ = tree_cov(d["capabilities"], delivered)
    musts = {c["id"] for c in d["capabilities"] if (c.get("priority") or "should") == "must"}
    for ph in d["plan"]:  # 阶段的条目都做完了，它排进来的必须需求项还没有任何作品兑现 → 回看作品
        its = [it for x in ph.get("sprints", []) for it in x.get("items", [])]
        if its and all(it.get("status") in ("closed", "skipped") for it in its):
            in_phase = {c for it in its for f in (it.get("from") or []) if f.startswith("C") for c in cap_below(f)}
            for c in sorted({c for c in in_phase & musts if not work_cov(c)}, key=lambda x: int(x[1:])):
                if not any(g["id"] == c for g in gaps["works"]):
                    gaps["works"].append({"code": "must_undelivered", "id": c})
    if d["capabilities"]:
        groups = {x.get("group") for x in d["design"]}
        if "产品设计" not in groups:
            gaps["design"].append({"code": "no_product_design", "id": ""})
        if "技术设计" not in groups:
            gaps["design"].append({"code": "no_tech_design", "id": ""})
    for it in items:
        if it.get("status") == "in-progress" and not it.get("accept"):
            gaps["plan"].append({"code": "no_accept", "id": it["id"]})
        if it.get("status") == "closed" and not str(it.get("result") or "").strip():
            gaps["plan"].append({"code": "no_result", "id": it["id"]})
    prof = profile_of(d)
    weight = prof["weight"]
    for k in gaps:  # 这类项目不看的断点（st50）
        gaps[k] = [g for g in gaps[k] if g["code"] not in prof["off"]]
    # 期限与等待（st51）：过期 / 快到期 / 等的日子到了 排在最前；等待中的受阻条目不算「卡住要拍板」
    soon = (datetime.date.fromisoformat(tdy) + datetime.timedelta(days=DUE_SOON_DAYS)).isoformat()
    live = [it for it in items if it.get("status") not in ("closed", "skipped")]
    dated = sorted((it for it in live if is_date(it.get("due"))), key=lambda it: it["due"])
    attention = [{"code": "overdue", "id": it["id"]} for it in dated if it["due"] < tdy]
    attention += [{"code": "due_soon", "id": it["id"]} for it in dated if tdy <= it["due"] <= soon]
    attention += [{"code": "waiting_due", "id": it["id"]} for it in live if is_waiting(it) and is_date(it["waiting"].get("until")) and it["waiting"]["until"] <= tdy]
    attention += [{"code": "feedback", "id": f["id"]} for f in d["feedback"] if (f.get("status") or "open") == "open"]
    attention += [{"code": "blocked", "id": it["id"]} for it in items if it.get("status") == "blocked" and not is_waiting(it)]
    waiting = [{"id": it["id"], "for": it["waiting"].get("for", ""), "until": it["waiting"].get("until", "")} for it in live if is_waiting(it)]
    sp = active_sprint(d)
    round_ = set()
    if sp:
        round_.add("plan")
        for it in sp.get("items", []):
            for ref in (it.get("from") or []) + (it.get("design") or []) + (it.get("impact") or []):
                a = aspect_of(ref)
                if a:
                    round_.add(a)
    aspects = {}
    for k, _ in ASPECTS:
        state = "empty" if not count[k] else ("gap" if gaps[k] else "ok")
        aspects[k] = {"state": state, "count": count[k], "gaps": gaps[k], "round": k in round_}
    base = baseline_of(d)
    need = [k for k in base if weight[k] != "skip"]  # 可省的方面不拦「蓝图已立」
    mode = "iter" if (d.get("meta") or {}).get("baselineAt") or all(base[k] == 1 for k in need) else "build"
    # 下一步：沿「为什么 → … → 计划」上游优先走一遍，第一个有问题的方面就是它（起步期里断点与「起了个头」也算问题）；
    # 用户的意见 / 受阻排在「补空项」之后、其余之前；迭代期再按上游顺序修断点；都没有就推进当前迭代（design D8）
    walk = None
    for k, _ in ASPECTS:
        if k == "works":
            continue
        if aspects[k]["state"] == "empty":
            if weight.get(k) == "skip":
                continue  # 可省的方面空着不催
            walk = {"kind": "fill", "aspect": k, "id": ""}
            break
        if mode == "build" and k != "plan":
            if gaps[k]:
                walk = {"kind": "gap", "aspect": k, "id": gaps[k][0]["id"], "code": gaps[k][0]["code"]}
                break
            if base[k] == 0.5:
                walk = {"kind": "complete", "aspect": k, "id": ""}
                break
    nxt = None
    if prof["mode"] == "do":
        # 做事类（st51）：期限 > 用户的意见 > 手上正在做的 > 卡住要拍板的 > 蓝图里还空着的
        first = next((a for a in attention if a["code"] in DEADLINE_CODES), None) or next((a for a in attention if a["code"] == "feedback"), None)
        if first:
            nxt = {"kind": first["code"], "aspect": "", "id": first["id"]}
        if not nxt and sp:
            hit = [it for it in sp.get("items", []) if it.get("status") == "in-progress"]
            if hit:
                nxt = {"kind": "continue", "aspect": "plan", "id": hit[0]["id"]}
        if not nxt:
            stuck = next((a for a in attention if a["code"] == "blocked"), None)
            if stuck:
                nxt = {"kind": "blocked", "aspect": "", "id": stuck["id"]}
    else:
        nxt = walk if walk and walk["kind"] == "fill" else None
        if not nxt and attention:
            nxt = {"kind": attention[0]["code"], "aspect": "", "id": attention[0]["id"]}
    if not nxt and walk:
        nxt = walk
    if not nxt:
        for k, _ in ASPECTS:
            if gaps[k]:
                nxt = {"kind": "gap", "aspect": k, "id": gaps[k][0]["id"], "code": gaps[k][0]["code"]}
                break
    if not nxt and sp:
        for st, kind in (("in-progress", "continue"), ("new", "start")):
            hit = [it for it in sp.get("items", []) if it.get("status") == st]
            if hit:
                nxt = {"kind": kind, "aspect": "plan", "id": hit[0]["id"]}
                break
    if not nxt:
        nxt = {"kind": "plan_next", "aspect": "plan", "id": ""}
    # —— 起步期 / 迭代期（design D8；st19） ——
    cur_ph = next((ph for ph in d["plan"] if sp and any(x is sp for x in ph.get("sprints", []))), None)

    def done_total(its):
        return sum(1 for it in its if it.get("status") in ("closed", "skipped")), len(its)

    phases = []
    for ph in d["plan"]:
        its = [it for x in ph.get("sprints", []) for it in x.get("items", [])]
        dn, tt = done_total(its)
        state = "cur" if ph is cur_ph else ("done" if tt and dn == tt else "todo")
        phases.append({"id": ph["id"], "title": ph.get("title", ""), "state": state, "done": dn, "total": tt})
    sprints = []
    for x in (cur_ph.get("sprints", []) if cur_ph else []):
        its = x.get("items", [])
        dn, tt = done_total(its)
        touches = []
        for it in its:
            for ref in it.get("impact") or []:
                a = aspect_of(ref)
                if a and a not in touches:
                    touches.append(a)
        touches = [k for k, _ in ASPECTS if k in touches]  # 按方面的固定顺序
        going = any(it.get("status") == "in-progress" for it in its)  # 不是当前迭代、却也有条目在做：并行推进（st50）
        state = "cur" if x is sp else ("done" if tt and dn == tt else "going" if going else "todo")
        sprints.append({"id": x["id"], "title": x.get("title", ""), "state": state, "done": dn, "total": tt, "touches": touches})
    for k, _ in ASPECTS[:-1]:
        aspects[k]["base"] = base.get(k)  # 作品没有「基本完整」的判据：None
        aspects[k]["weight"] = weight.get(k, "")  # must / light / skip；作品没有
        aspects[k]["iters"] = [x["id"] for x in sprints if k in x["touches"]]
    rhythm = rhythm_of(d, sp, cur_ph, items, aspects, mode)
    return {"aspects": aspects, "attention": attention, "waiting": waiting, "sprint": sp["id"] if sp else "", "next": nxt, "rhythm": rhythm,
            "kind": {"mode": prof["mode"], "name": prof["name"]}, "depth": prof["depth"], "mode": mode, "phase": cur_ph["id"] if cur_ph else "", "phases": phases, "sprints": sprints}


# ---------- 节奏信号（st38）：只是提示，不改「下一步」；页面 computeStatus 里同一套（对照测试） ----------
RHYTHM_LABEL = {"consolidate": "该停下来盘整了", "review_due": "做完了，写一句回顾", "refine_next": "该细化下一批了", "plan_too_far": "远处的迭代写得太细了", "verify_doubts": "有存疑的地方，排一条梳理去验证",
                "ease_aspect": "有的方面也许用不上：问他要不要从简或不填"}
MAX_REVIEW = 500
STALE_DAYS = 21


def days_since(at):
    try:
        t = datetime.datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return 0
    return (datetime.datetime.now(datetime.timezone.utc) - t).days


def sprint_nums(d):
    """迭代的层级序号（st65）：{sp 编号: "阶段序号.阶段内第几个"}。按当前位置现算、不进数据——调了顺序它跟着变，编号（sp7）永不变。"""
    return {sp["id"]: f"{i}.{j}" for i, ph in enumerate(d["plan"], 1) for j, sp in enumerate(ph.get("sprints", []), 1)}


def resolve_num(d, s):
    """用户照页面说「2」「2.1」时，按当前位置解析成阶段 / 迭代的编号；不是这种写法、或没有这个位置，原样返回。"""
    m = re.match(r"^(\d+)(?:\.(\d+))?$", str(s).strip())
    if not m:
        return s
    i, j = int(m.group(1)), m.group(2)
    if not 1 <= i <= len(d["plan"]):
        return s
    ph = d["plan"][i - 1]
    if j is None:
        return ph["id"]
    sps = ph.get("sprints", [])
    return sps[int(j) - 1]["id"] if 1 <= int(j) <= len(sps) else s


def review_due(d, pno, sno):
    """收口回顾（st41）：最近做完、还没写回顾的那个迭代（及它所在、也做完了的阶段）；老项目只提最近一个，不翻旧账。"""
    done = lambda its: bool(its) and all(it.get("status") in ("closed", "skipped") for it in its)
    last = None
    for ph in d["plan"]:
        for x in ph.get("sprints", []):
            if done(x.get("items", [])):
                last = (ph, x)
    if not last:
        return None
    ph, x = last
    why = []
    if not str(x.get("review") or "").strip():
        why.append(tr("迭代 {0}「{1}」做完了，还没写回顾", sno[x['id']], x.get('title', '')))
    ph_items = [it for y in ph.get("sprints", []) for it in y.get("items", [])]
    if done(ph_items) and not str(ph.get("review") or "").strip():
        why.append(tr("阶段 {0}「{1}」也做完了，还没写回顾", pno[ph['id']], ph.get('title', '')))
    return {"code": "review_due", "why": why} if why else None


def rhythm_of(d, sp, cur_ph, items, aspects, mode="iter"):
    out = []
    declined = {x.get("code") for x in ((d.get("prefs") or {}).get("declined") or []) if isinstance(x, dict) and x.get("code")}
    done = lambda it: it.get("status") in ("closed", "skipped")
    pno = {ph["id"]: i for i, ph in enumerate(d["plan"], 1)}
    sps = [x for ph in d["plan"] for x in ph.get("sprints", [])]
    sno = sprint_nums(d)
    if cur_ph and sp:
        its = [it for x in cur_ph.get("sprints", []) for it in x.get("items", [])]
        # 盘整：满足两条以上
        why = []
        bad = sum(1 for it in its if it.get("status") in ("blocked", "skipped") and not is_waiting(it))  # 纯粹在等的不算（st51）
        if its and (bad >= 3 or bad / len(its) >= 0.3) and bad:
            why.append(tr("阶段 {0} 有 {1} / {2} 条受阻或放弃", pno[cur_ph['id']], bad, len(its)))
        open_fb = sum(1 for f in d["feedback"] if (f.get("status") or "open") == "open")
        if open_fb >= 3:
            why.append(tr("{0} 条意见还没处理", open_fb))
        n_gaps = sum(len(a["gaps"]) for a in aspects.values())
        if n_gaps >= 4:
            why.append(tr("积了 {0} 个断点", n_gaps))
        starts = [it["startedAt"] for it in sp.get("items", []) if it.get("startedAt")]
        if starts and not all(done(it) for it in sp.get("items", [])) and days_since(min(starts)) > STALE_DAYS:
            why.append(tr("迭代 {0} 开始 {1} 天了还没做完", sno[sp['id']], days_since(min(starts))))
        if len(why) >= 2:
            out.append({"code": "consolidate", "why": why})
    # 存疑没人验证（st44）：有存疑的蓝图条目，却没有没做完的计划条目连着它 → 提议排一条梳理
    qs = [x["id"] for c in CERT_COLLS for x in d.get(c) or [] if x.get("certainty") == "questioned"]
    linked = {r for it in items if it.get("status") not in ("closed", "skipped") for r in (it.get("from") or []) + (it.get("design") or []) + (it.get("impact") or [])}
    left = [q for q in qs if q not in linked]
    doubts = {"code": "verify_doubts", "why": [tr("存疑的 {0} 等 {1} 条 还没有安排验证", tr("、").join(left[:3]), len(left)) if len(left) > 3
                                              else tr("存疑的 {0} 还没有安排验证", tr("、").join(left[:3]))]} if left else None
    review = review_due(d, pno, sno)
    if review:
        out.append(review)
    if cur_ph and sp:
        its = [it for x in cur_ph.get("sprints", []) for it in x.get("items", [])]
        # 该细化下一批：当前阶段 ≥80%（至少 3 条），下一阶段没有 / 没迭代 / 没条目
        if len(its) >= 3 and sum(1 for it in its if done(it)) / len(its) >= 0.8:
            k = d["plan"].index(cur_ph)
            nxt_ph = d["plan"][k + 1] if k + 1 < len(d["plan"]) else None
            empty = nxt_ph is None or not any(x.get("items") for x in nxt_ph.get("sprints", []))
            if empty:
                tail = tr("后面还没有阶段") if nxt_ph is None else tr("阶段 {0} 还没有迭代或条目", pno[nxt_ph['id']])
                out.append({"code": "refine_next", "why": [tr("阶段 {0} 已完成 {1} / {2}", pno[cur_ph['id']], sum(1 for it in its if done(it)), len(its)), tail]})
        # 计划过细过远：当前迭代之后、隔一个以上的未开始迭代，已有 ≥3 条且都写了验收
        i = sps.index(sp)
        for x in sps[i + 2:]:
            xi = x.get("items", [])
            if len(xi) >= 3 and all(it.get("status") == "new" for it in xi) and all(it.get("accept") for it in xi):
                out.append({"code": "plan_too_far", "why": [tr("迭代 {0}「{1}」还没开始，已写了 {2} 条、每条都有验收", sno[x['id']], x.get('title', ''), len(xi))]})
                break
    if doubts:
        out.append(doubts)
    # 也许用不上（st60）：还在起步期，计划却已做完好几条，「必须」的方面还没补完整 → 提议从简或不填（不是催着补）
    n_done = sum(1 for it in items if it.get("status") == "closed")
    lag = [k for k, a in aspects.items() if k != "why" and a.get("weight") == "must" and a.get("base") is not None and a["base"] < 1]
    if mode == "build" and n_done >= EASE_AFTER and lag:
        L = profile_of(d)["labels"]
        out.append({"code": "ease_aspect", "why": [tr("计划已做完 {0} 条", n_done), tr("「{0}」还没补完整，也没碍着往下做", tr("」「").join(L[k] for k in lag))]})
    return [r for r in out if r["code"] not in declined]


def baseline_of(d):
    d = live_view(d)
    """七个方面「立起来没有」：0 空 · 0.5 起了个头 · 1 基本完整（判据见 design D8，页面里同一套）。"""
    why = d.get("why") or {}
    per, sc, caps = d["personas"], d["scenarios"], d["capabilities"]
    covered = {s for c in caps for s in (c.get("scenarios") or [])}
    groups = {x.get("group") for x in d["design"]}
    rules = {
        "why": (bool(why.get("background") or why.get("goals") or why.get("nonGoals")), bool(why.get("goals")) and bool(why.get("nonGoals"))),
        "personas": (bool(per), bool(per) and all(p.get("pains") for p in per)),
        "journeys": (bool(d["journeys"]), any(len(j.get("steps") or []) >= 3 for j in d["journeys"])),
        "scenarios": (bool(sc), bool(sc) and all(any(s.get("persona") == p["id"] for s in sc) for p in per)),
        "capabilities": (bool(caps), bool(caps) and all(s["id"] in covered for s in sc) and any((c.get("priority") or "should") == "must" for c in caps)),
        "requirements": (bool(d["requirements"]), bool(d["requirements"])),
        "design": (bool(d["design"]), {"概述", "产品设计", "技术设计"} <= groups),
    }
    weight = profile_of(d)["weight"]  # 可轻 / 可省的方面：有内容就算完整（st50）
    return {k: (1 if (full if weight[k] == "must" else started) else 0.5 if started else 0) for k, (started, full) in rules.items()}


GAP_TEXT = {  # {personas} 这类占位换成这个项目的叫法（profile_of 的 labels）
    "persona_no_scenario": "{personas} {id} 还没有任何{scenarios}——他在什么时候、想做成什么？",
    "scenario_uncovered": "{scenarios} {id} 还没归纳进任何{cap}——它要求作品 / 工具做到什么？",
    "must_unplanned": "{must_cap} {id} 还没排进计划——拆成条目放进某个迭代",
    "no_product_design": "有{cap}了，还没有{g_product}——用户打开后看到什么、怎么用？",
    "no_tech_design": "有{cap}了，还没有{g_tech}——用什么做出来？先找最省的路",
    "no_accept": "{id} 在做，但还没写「怎么算做好」",
    "no_result": "{id} 已完成，但没写结果（交付了什么、怎么验的）",
    "must_undelivered": "{must_cap} {id} 所在阶段已做完，还没有任何{works}兑现它——做出来的东西在哪、怎么试？记成{works}",
}


def gap_text(g, L):
    return tr(GAP_TEXT[g["code"]], id=g["id"], **L)


@uses_lang(1)
def next_text(n, d):
    lbl = profile_of(d)["labels"]
    k = n["kind"]
    if k == "fill":
        return tr("先补「{0}」——它还是空的（SKILL.md 访谈表里这一步问什么）", lbl[n['aspect']])
    if k == "complete":
        return tr("把「{0}」补完整——起了个头，还没到基本完整（判据见 SKILL.md「每次被叫到时」第 6 条）", lbl[n['aspect']])
    if k == "feedback":
        f = next(x for x in d["feedback"] if x["id"] == n["id"])
        return tr("先回应用户意见 {0}（针对 {1}）：「{2}」", n['id'], f['target'], f['text'][:40]) if f.get("target") else tr("先回应用户意见 {0}：「{1}」", n['id'], f['text'][:40])
    if k == "blocked":
        return tr("{0} 受阻——问用户拍板，或换个做法", n['id'])
    if k in DEADLINE_CODES:
        it = next(x for x in all_items(d) if x["id"] == n["id"])
        who = tr("（{0}）", it['owner']) if it.get("owner") else ""
        if k == "waiting_due":
            return tr("{0}{1} 等的日子到了（在等：{2}）——去看看有没有结果，有了就接着办，没有就改个日子", n['id'], who, it['waiting'].get('for', ''))
        days = (datetime.date.fromisoformat(it["due"]) - datetime.date.fromisoformat(today())).days
        if k == "overdue":
            return tr("{0}{1}「{2}」已过期 {3} 天（{4} 到期）——先办它，或和用户改期限", n['id'], who, it.get('title', ''), -days, it['due'])
        if days == 0:
            return tr("{0}{1}「{2}」今天到期（{3}）——先办它", n['id'], who, it.get('title', ''), it['due'])
        return tr("{0}{1}「{2}」还有 {3} 天到期（{4}）——先办它", n['id'], who, it.get('title', ''), days, it['due'])
    if k == "gap":
        return tr("回看「{0}」：{1}", lbl[n["aspect"]], gap_text(n, lbl))
    if k == "continue":
        return tr("继续做 {0}（当前迭代里进行中的）", n['id'])
    if k == "start":
        return tr("开始做 {0}（当前迭代里下一件）", n['id'])
    return tr("各方面都没有断点：和用户定下一个迭代要做什么（或收口当前阶段）")


def cmd_status(a):
    text, _, d = load(a.file)
    mine, cur = shell_version(text), shell_version(read_shell())
    if mine < cur and not a.json:
        news = shell_news(mine, cur)
        print(tr("外壳：第 {0} 版，技能里已有第 {1} 版（新：{2}） —— 跑 `upgrade` 换新（数据不动），并用一句话告诉用户多了什么；下一次写入也会自动换", mine, cur, news) if news
              else tr("外壳：第 {0} 版，技能里已有第 {1} 版 —— 跑 `upgrade` 换新（数据不动），并用一句话告诉用户多了什么；下一次写入也会自动换", mine, cur))
    if mine == cur and shell_differs(text) and not a.json:
        print(tr("外壳：{0}", tr(SHELL_CHANGED)))
    e, _ = validate(d)
    if e:
        fail(tr("数据自检不过，先 check 修好再看状态"), 1)
    st = status_data(d)
    if a.json:
        print(json.dumps({**st, "prefs": d.get("prefs") or empty_prefs()}, ensure_ascii=False, indent=1))
        return
    pno = {ph["id"]: i for i, ph in enumerate(d["plan"], 1)}
    sno = sprint_nums(d)  # 层级序号（st65）：阶段 2 的第一个迭代是「迭代 2.1」
    pt = prefs_text(d.get("prefs"), profile_of(d)["labels"])
    print(tr("协作偏好：{0}", tr("；").join(pt) if pt else tr("还没记（用户说起希望怎么配合时，记进 prefs）")))
    ss = d.get("sessions") or []
    if ss:  # 上次谈到哪了（st61）：你看不到以前的对话，这几行就是接上的依据
        x = ss[-1]
        print(tr("最近会话：{0}「{1}」（更新于 {2}，共 {3} 次）——{4}", x['id'], x.get('title', ''), x.get('updatedAt'), len(ss), x["summary"]) if x.get("summary")
              else tr("最近会话：{0}「{1}」（更新于 {2}，共 {3} 次）", x['id'], x.get('title', ''), x.get('updatedAt'), len(ss)))
        for pt_ in x.get("points", [])[-4:]:
            print(f"    · [{trl(POINT_LABEL, pt_.get('kind'), '')}] {pt_.get('text')}" + (" ← " + " ".join(pt_["refs"]) if pt_.get("refs") else ""))
        ops = open_points(d)
        if ops:
            shown = tr("；").join(f"{sx['id']}#{p_['n']} {p_['text']}" for sx, p_ in ops[:3])
            print(tr("还没定的 {0} 条：{1}……（`sessions --open` 看全部）", len(ops), shown) if len(ops) > 3 else tr("还没定的 {0} 条：{1}", len(ops), shown))
        behind = notes_behind(d)
        if behind and behind >= note_nudge(d) and not digest_off(d):
            print(tr("摘要落后：上一笔之后又写了 {0} 次文件——这一轮有了决定或做完一段，先 `note` 记一笔", behind))
    if digest_level(d) in DIGEST_HOW:
        print(tr("摘要怎么记：{0}", tr(DIGEST_HOW[digest_level(d)])))
    if not ss and not digest_off(d):
        print(tr("会话摘要：还没有——这一轮有了决定、做完一段、留了没定的问题，用 `note` 记（第一笔加 --new --title）"))
    mark = {"empty": tr("空"), "ok": tr("有"), "gap": tr("需回看")}
    bm = {0: tr("空"), 0.5: tr("起了个头"), 1: tr("基本完整")}
    prof = profile_of(d)
    L = prof["labels"]
    need = [k for k, _ in ASPECTS[:-1] if st["aspects"][k]["weight"] in ("must", "light")]
    n_full = sum(1 for k in need if st["aspects"][k]["base"] == 1)
    skips = [L[k] for k, _ in ASPECTS[:-1] if st["aspects"][k]["weight"] == "skip"]
    lights = [L[k] for k, _ in ASPECTS[:-1] if st["aspects"][k]["weight"] == "light"]
    sk, lt = tr("、").join(skips), tr("、").join(lights)
    tail = (tr("——{0}可以不填；{1}从简", sk, lt) if skips and lights else tr("——{0}可以不填", sk) if skips else tr("——{0}从简", lt) if lights else "")
    print(tr("类型：{0}（{1}类）· 详略：{2}", prof['name'], tr(PROFILES[prof['mode']]['name']), tr(DEPTHS[prof['depth']]['name'])) + tail +
          (tr("；叫法见各行") if prof["mode"] != "create" else ""))
    print(tr("时期：{0}", tr("迭代期（蓝图已立）") if st["mode"] == "iter" else tr("起步期（搭蓝图：{0} / {1} 基本完整）", n_full, len(need))))
    lg = d.get("log") or []
    if lg:
        print(tr("最近修改：rev {0}（{1}）{2}", lg[-1].get('rev'), lg[-1].get('at') or lg[-1].get('date'), lg[-1].get('text')))
    for k, _ in ASPECTS:
        x = st["aspects"][k]
        l = L[k]
        extra = ""
        if k != "plan":
            extra = tr("　") + ((tr("本阶段动过：{0}", tr("、").join(tr("迭代 {0}", sno[i]) for i in x["iters"]))) if st["mode"] == "iter" and x["iters"] else
                           (tr("做出来再记") if x["base"] is None else bm[x["base"]]) if st["mode"] == "build" else "")
        if k == "works" and x["count"]:
            rc = {r: sum(1 for w in d.get("works") or [] if w.get("role", "final") == r) for r in WORK_ROLES}
            extra = (extra.rstrip() + tr("　") + " · ".join(f"{tr(WORK_ROLE_LABEL[r])} {n}" for r, n in rc.items() if n))
        if x.get("weight") == "skip" and not x["count"]:
            print(tr("{0}：可不填（0）", l))
            continue
        print(tr("{0}：{1}（{2}）", l, mark[x['state']], x['count']) + extra.rstrip())
        for g in x["gaps"]:
            print("    · " + gap_text(g, L))
    for t in st["attention"]:
        print({"feedback": tr("要回应：意见 {0}", t["id"]), "blocked": tr("受阻：{0}", t["id"]), "overdue": tr("已过期：{0}", t["id"]),
               "due_soon": tr("快到期：{0}", t["id"]), "waiting_due": tr("等的日子到了：{0}", t["id"])}[t["code"]])
    for w in st["waiting"]:
        print(tr("等待中：{0}（在等：{1} · 到 {2}）", w['id'], w['for'], w['until']) if w["until"] else tr("等待中：{0}（在等：{1}）", w['id'], w['for']))
    for ph in st["phases"]:
        print(tr("阶段 {0}（{1}）{2}：{3} {4}/{5}", pno[ph['id']], ph['id'], ph['title'], {"cur": tr("当前"), "done": tr("完成"), "todo": tr("未开始")}[ph['state']], ph['done'], ph['total']))
    for x in st["sprints"]:
        print(tr("  迭代 {0}（{1}）{2}：{3} {4}/{5}", sno[x['id']], x['id'], x['title'], {"cur": tr("当前"), "done": tr("完成"), "todo": tr("未开始"), "going": tr("也在做")}[x['state']], x['done'], x['total']) + (tr("　改了：{0}", tr("、").join(L[a] for a in x["touches"])) if x["touches"] else ""))
    for r in st["rhythm"]:
        print(tr("节奏：{0}（{1}）——{2}", tr(RHYTHM_LABEL[r['code']]), r['code'], tr("；").join(r["why"])))
    print(tr("当前迭代：{0}", st["sprint"] or tr("（没有）")))
    nx = next_text(st["next"], d)
    if st["next"]["kind"] in ("fill", "complete") and any(r["code"] == "ease_aspect" for r in st["rhythm"]):
        nx += tr("　——但先看上面的节奏行：这块也许用不上，问他要不要从简或不填，别直接催着补")
    print(tr("下一步：{0}", nx))


# ---------- 英文对照表（整块由脚本替换：两行标记之间是一段合法 JSON，键 = 中文模板，值 = 英文模板，占位 {0} {1}… 与中文一致） ----------
# i18n-en-begin
EN = json.loads(r"""{
"  迭代 {0}（{1}）{2}：{3} {4}/{5}": "  Iteration {0} ({1}) {2}: {3} {4}/{5}",
"# {0}（{1}，rev {2}，{3}）— {4}": "# {0} ({1}, rev {2}, {3}) - {4}",
"--detail 只能跟一条要点一起用（一次命令记一条，细节挂在它下面）": "--detail can only be used with a single point (one point per command, with details attached under it)",
"--kind 应为 {0} 之一": "--kind should be one of {0}",
"--resolve {0}：找不到这条「还没定」的要点（写法 T1#3；`rb.py sessions <文件> --open` 列出全部）": "--resolve {0}: cannot find this \"Open\" point (format T1#3; `rb.py sessions <file> --open` lists them all)",
"Backlog：{0}": "Later: {0}",
"[提醒]": "[Warning]",
"[通过]": "[OK]",
"[错误]": "[Error]",
"design（依据设计）": "design (which Design it follows)",
"design（设计）": "design (Design)",
"from（兑现哪些需求项）": "from (which Needs it delivers)",
"from（源于）": "from (From)",
"impact（影响）": "impact (Affects)",
"log[{0}]：at 应为 UTC 时刻（形如 2026-11-27T16:12:00Z），实为 {1!r}": "log[{0}]: at must be a UTC time (like 2026-11-27T16:12:00Z), got {1!r}",
"log[{0}]：rev 应为整数": "log[{0}]: rev must be an integer",
"log[{0}]：text 必填（这一版改了什么）": "log[{0}]: text is required (what changed in this version)",
"log（修改记录）应为数组": "log (change log) must be an array",
"meta.kind 应为 {0} 之一，实为 {1!r}": "meta.kind must be one of {0}, got {1!r}",
"meta.labels 应为 {{叫法键: 文字}}": "meta.labels must be {{term key: text}}",
"meta.labels 里的 {0} 不认识（可用：{1}）": "meta.labels has an unknown key {0} (allowed: {1})",
"meta.labels.{0} 应为 1–{1} 个字的文字": "meta.labels.{0} must be text of 1-{1} characters",
"meta.lang 应为 zh / en 之一": "meta.lang must be zh or en",
"meta.name（项目名）必填": "meta.name (project name) is required",
"prefs.declined 应为数组": "prefs.declined should be an array",
"prefs.declined[{0}]：text 必填（拒绝过的建议是什么）": "prefs.declined[{0}]: text is required (what suggestion was declined)",
"prefs.weight 应为 {{方面: must / light / skip}}": "prefs.weight should be {{aspect: must / light / skip}}",
"prefs.weight 里的 {0} 不认识（可用：{1}）": "prefs.weight has an unknown {0} (allowed: {1})",
"prefs.weight.why 只能是 must——「为什么」是出发点，不能省": "prefs.weight.why can only be must - Why is the starting point and cannot be skipped",
"prefs.weight.{0} 应为 {1} 之一，实为 {2!r}": "prefs.weight.{0} should be one of {1}, got {2!r}",
"prefs.{0} 应为 {1} 或空，实为 {2!r}": "prefs.{0} should be {1} or empty, got {2!r}",
"prefs.{0} 应为文字数组": "prefs.{0} should be an array of text",
"prefs（协作偏好）应为对象": "prefs (Working preferences) should be an object",
"remove {0}：找不到编号 {1}": "remove {0}: no ID {1} found",
"remove {0}：没有这一项": "remove {0}: there is no such entry",
"requests[{0}]：at 应为 UTC 时刻（形如 2026-11-27T16:12:00Z）": "requests[{0}]: at should be a UTC time (like 2026-11-27T16:12:00Z)",
"requests[{0}]：rev 应为整数": "requests[{0}]: rev should be an integer",
"requests[{0}]：rid 应为不超过 {1} 个字符的文字": "requests[{0}]: rid should be text of at most {1} characters",
"requests[{0}]：text 必填（办了什么，不超过 {1} 个字）": "requests[{0}]: text is required (what was done, at most {1} characters)",
"requests（请求的回执）应为数组": "requests (Request slip receipts) should be an array",
"rev {0} · 画像 {1} · 旅程 {2} · 场景 {3} · 需求项 {4} · 约束 {5} · 设计 {6} · 条目 {7} · 错误 {8} · 提醒 {9}": "rev {0} · Personas {1} · Journeys {2} · Scenarios {3} · Needs {4} · Constraints {5} · Design {6} · Items {7} · Errors {8} · Warnings {9}",
"schema 应为 1，实为 {0!r}": "schema should be 1, got {0!r}",
"sessions[{0}]：id 应形如 T1": "sessions[{0}]: id should look like T1",
"sessions（会话摘要）应为数组": "sessions (session summaries) must be an array",
"set 的每项应为 [路径, 值]：{0!r}": "Each set entry should be [path, value]: {0!r}",
"why.{0} 应为段落数组（每项一段文字）": "why.{0} must be an array of paragraphs (one paragraph of text each)",
"{0:,} 个文件": "{0:,} files",
"{0}  {1}  「{2}」  {3}": "{0}  {1}  \"{2}\"  {3}",
"{0} {1} [{2} · {3}] {4} —— {5}：{6}": "{0} {1} [{2} · {3}] {4} - {5}: {6}",
"{0} {1} 条": "{0} {1} item(s)",
"{0} {1}{2} {3}：{4}；卡点：{5}": "{0} {1}{2} {3}: {4}; stuck on: {5}",
"{0} {1}{2}（{3}）{4}：": "{0} {1}{2} ({3}) {4}:",
"{0} {1}{2}（{3}）当{4}，我想{5}": "{0} {1}{2} ({3}) When {4}, I want to {5}",
"{0} · {1} · 主要 {2}": "{0} · {1} · mostly {2}",
"{0} —— 文件一个字节都没改": "{0} - the file was not changed at all",
"{0} 受阻——问用户拍板，或换个做法": "{0} is Blocked - ask the user to decide, or try another way",
"{0} 太大了（{1} 个文件，{2:.1f} MB），不复制快照（上限 {3} 个文件 / {4} MB）。项目用 git 的话记下当时的提交：--ref \"git:$(git rev-parse --short HEAD)\"；不用 git 就先打个压缩包另存，再用 --ref 写它在哪 —— 什么都没写": "{0} is too big ({1} files, {2:.1f} MB), so no snapshot copy is made (limit {3} files / {4} MB). If the project uses git, note the commit at this point: --ref \"git:$(git rev-parse --short HEAD)\"; if not, save a zip file elsewhere first, then use --ref to say where it is - nothing was written",
"{0} 太大了（超过 {1} 个文件，{2:.1f} MB），不复制快照（上限 {3} 个文件 / {4} MB）。项目用 git 的话记下当时的提交：--ref \"git:$(git rev-parse --short HEAD)\"；不用 git 就先打个压缩包另存，再用 --ref 写它在哪 —— 什么都没写": "{0} is too big (over {1} files, {2:.1f} MB), so no snapshot copy is made (limit {3} files / {4} MB). If the project uses git, note the commit at this point: --ref \"git:$(git rev-parse --short HEAD)\"; if not, save a zip file elsewhere first, then use --ref to say where it is - nothing was written",
"{0} 字": "{0} characters",
"{0} 已存在，不覆盖": "{0} already exists; not overwriting",
"{0} 应为对象": "{0} must be an object",
"{0} 应为对象（background / goals / nonGoals）": "{0} must be an object (background / goals / nonGoals)",
"{0} 应为数组": "{0} must be an array",
"{0} 意见（{1}）：{2}": "{0} Feedback ({1}): {2}",
"{0} 改为{1}": "{0} changed to {1}",
"{0} 条意见还没处理": "{0} piece(s) of Feedback not yet handled",
"{0} 没有登记 {1}（`rb.py attach ls` 看有哪些）—— 什么都没写": "{0} has no registered {1} (`rb.py attach ls` shows what there is) - nothing was written",
"{0} 没有第 {1} 个版本（现有 {2} 个）—— 什么都没写": "{0} has no version {1} (it has {2}) - nothing was written",
"{0} 状态改为{1}": "{0} status changed to {1}",
"{0} 用户在页面上提出": "{0} Raised by the user on the page",
"{0} 登记的历史版本 {1} 在 {2}/ 里找不到——`rb.py snapshot … --rm` 删掉这条记录，或把文件放回去": "{0} lists Earlier version {1}, but it is not in {2}/ - run `rb.py snapshot … --rm` to remove the record, or put the file back",
"{0} 登记的附件 {1} 在 {2}/ 里找不到文件": "{0} lists attachment {1}, but no such file was found in {2}/",
"{0} 的入口找不到了：{1} —— 什么都没写": "The entry for {0} can no longer be found: {1} - nothing was written",
"{0} 的入口是一段文字，直接给用户（让他复制）：\n{1}": "The entry for {0} is a piece of text; give it to the user directly (so they can copy it):\n{1}",
"{0} 的步骤": "Steps of {0}",
"{0} 的第 {1} 个版本": "Version {1} of {0}",
"{0} 的第 {1} 条要点": "Point {1} of {0}",
"{0} 的附件 {1}": "Attachment {1} of {0}",
"{0} 等 {1} 处": "{0} and {1} others",
"{0} 记的是 {1}，页面是 {2}：打开着的页面可能刷新得不对——`rb.py upgrade` 重写它": "{0} records {1}, but the page is {2}: an open page may refresh incorrectly - run `rb.py upgrade` to rewrite it",
"{0} 迭代 {1} {2}": "{0} Iteration {1} {2}",
"{0} 里找不到数据岛 <script type=\"application/json\" id=\"rb-data\">——不是 roadbook 文件，或外壳被改坏了": "Cannot find the data block <script type=\"application/json\" id=\"rb-data\"> in {0} - it is not a roadbook file, or the page shell was damaged",
"{0} 阶段 {1} {2}": "{0} Phase {1} {2}",
"{0}/{1} 没有登记（孤儿文件）—— 用 `rb.py attach add` 登记，或删掉": "{0}/{1} is not registered (orphan file) - register it with `rb.py attach add`, or delete it",
"{0}{1} 等的日子到了（在等：{2}）——去看看有没有结果，有了就接着办，没有就改个日子": "{0}{1} The date you were waiting until has arrived (Waiting for: {2}) - check whether there is a result; if there is, carry on, if not, set a new date",
"{0}{1}「{2}」今天到期（{3}）——先办它": "{0}{1} \"{2}\" is due today ({3}) - do it first",
"{0}{1}「{2}」已过期 {3} 天（{4} 到期）——先办它，或和用户改期限": "{0}{1} \"{2}\" is overdue by {3} day(s) (due {4}) - do it first, or agree a new due date with the user",
"{0}{1}「{2}」还有 {3} 天到期（{4}）——先办它": "{0}{1} \"{2}\" is due in {3} day(s) ({4}) - do it first",
"{0}「{1}」": "{0} \"{1}\"",
"{0}「{1}」创建 {2} · 更新 {3} · rev {4}–{5}": "{0} \"{1}\" created {2} · updated {3} · rev {4}-{5}",
"{0}「{1}」已关闭，没写 impact（影响）—— 本次改写了哪些画像 / 场景 / 能力 / 需求 / 设计？一个都没改就写 [\"无\"]": "{0} \"{1}\" is closed but has no impact (Affects) - which Personas / Scenarios / Capabilities / Needs / Design did this change? If none, write [\"无\"]",
"{0}「{1}」是技术节，必须有一句白话摘要（summary）": "{0} \"{1}\" is a technical section and must have a plain-language summary (summary)",
"{0}「{1}」标题带迭代编号 —— 这些是「现在是什么」，按内容起名；迭代来由写在计划条目的 impact 里": "{0} \"{1}\" has an iteration number in its title - these describe \"what is true now\", so name them by content; put the iteration they came from in the plan Item's impact",
"{0}「{1}」的入口 {2} 找不到了——东西搬走了就改入口，不做了就把这件删掉": "{0} \"{1}\": its entry {2} can no longer be found - if it was moved, update the entry; if it is no longer being made, delete this Work",
"{0}「{1}」（新的一次会话）": "{0} \"{1}\" (new session)",
"{0}：accept（怎么算做完）应为文字数组（最多 {1} 条，每条不超过 {2} 个字）": "{0}: accept (Done when) must be an array of text (at most {1} items, each at most {2} characters)",
"{0}：at 应为 UTC 时刻": "{0}: at must be a UTC time",
"{0}：at 应为 UTC 时刻（带 Z）": "{0}: at should be a UTC time (ending in Z)",
"{0}：attachments 应为数组": "{0}: attachments must be an array",
"{0}：body 应为段落数组": "{0}: body must be an array of paragraphs",
"{0}：certainty 应为 {1} 之一（待定 / 确定 / 存疑 / 已废弃）": "{0}: certainty should be one of {1} (Pending / Settled / In doubt / Retired)",
"{0}：details 应为文字数组（最多 {1} 条，每条不超过 {2} 个字）": "{0}: details must be an array of text (at most {1} items, each at most {2} characters)",
"{0}：due（期限）应为日期（形如 2026-12-20），实为 {1!r}": "{0}: due (Due date) must be a date (like 2026-12-20), got {1!r}",
"{0}：entry 应为 {{kind, value}}，kind 是 {1} 之一": "{0}: entry should be {{kind, value}}, where kind is one of {1}",
"{0}：entry.value 必填（路径、网址或那段文字）": "{0}: entry.value is required (a path, a URL, or the text itself)",
"{0}：file 不得以 / 或盘符开头": "{0}: file must not start with / or a drive letter",
"{0}：file 不得含 .. 或反斜杠": "{0}: file must not contain .. or backslashes",
"{0}：file 第一段应是所属编号 {1}": "{0}: the first part of file should be the owning ID {1}",
"{0}：group 应为 {1} 之一": "{0}: group must be one of {1}",
"{0}：group 应为 概述 / 产品设计 / 技术设计 之一": "{0}: group must be one of 概述 / 产品设计 / 技术设计 (Summary / Product design / Technical design)",
"{0}：kind 应为 {1} 之一，实为 {2!r}": "{0}: kind must be one of {1}, got {2!r}",
"{0}：label 必填（这一版叫什么）": "{0}: label is required (what this version is called)",
"{0}：n 应为不重复的整数": "{0}: n must be a unique integer",
"{0}：owner（谁来办）应为 1–{1} 个字的文字": "{0}: owner (Owner) should be text of 1-{1} characters",
"{0}：parent（上级）应是同一类里存在的编号，实为 {1!r}": "{0}: parent (Parent) should be an ID that exists in the same group, got {1!r}",
"{0}：path 应在 {1}/ 下、不含 .. 或反斜杠": "{0}: path should be under {1}/ and contain no .. or backslash",
"{0}：points 应为数组（最多 {1} 条）": "{0}: points must be an array (at most {1} items)",
"{0}：priority 应为 must / should / could": "{0}: priority must be must / should / could",
"{0}：refs 应为编号数组（最多 {1} 个）": "{0}: refs must be an array of IDs (at most {1})",
"{0}：resolvedIn 只用在「还没定」的要点上，值是会话编号（T3）": "{0}: resolvedIn is only for \"Open\" points, and its value is a session ID (T3)",
"{0}：review 应为一段文字（≤{1} 字）": "{0}: review must be a piece of text (at most {1} characters)",
"{0}：role 应为 {1} 之一（成品 / 阶段版本 / 组成部分）": "{0}: role should be one of {1} (Final / Preview / Part)",
"{0}：state 应为 {1} 之一": "{0}: state should be one of {1}",
"{0}：status 应为 open / done": "{0}: status should be open / done",
"{0}：status 应为五态之一（{1}），实为 {2!r}": "{0}: status must be one of the five states ({1}), got {2!r}",
"{0}：summary 应为不超过 {1} 个字的文字": "{0}: summary must be text of at most {1} characters",
"{0}：text / path / ref 三选一（当时的文字 / 快照副本 / 外部引用），实有 {1}": "{0}: give exactly one of text / path / ref (the text as it was / a snapshot copy / an external reference), got {1}",
"{0}：text 应为 1–{1} 个字的文字": "{0}: text must be text of 1-{1} characters",
"{0}：title 应为 1–{1} 个字的文字": "{0}: title must be text of 1-{1} characters",
"{0}：type 应为 {1} 之一，实为 {2!r}": "{0}: type should be one of {1}, got {2!r}",
"{0}：versions 应为数组": "{0}: versions should be an array",
"{0}：waiting 应为 {{for: 在等什么, until: 到哪天（可选）}}": "{0}: waiting should be {{for: what you are waiting for, until: by what date (optional)}}",
"{0}：waiting.for（在等什么）应为 1–{1} 个字的文字": "{0}: waiting.for (what you are waiting for) should be text of 1-{1} characters",
"{0}：waiting.until 应为日期（形如 2026-12-20），实为 {1!r}": "{0}: waiting.until should be a date (like 2026-12-20), got {1!r}",
"{0}：{1}": "{0}: {1}",
"{0}：{1} 只能引用 {2} 开头的编号，实为 {3}": "{0}: {1} can only refer to IDs starting with {2}, got {3}",
"{0}：{1} 应为 UTC 时刻（形如 2026-11-27T16:12:00Z）": "{0}: {1} must be a UTC time (like 2026-11-27T16:12:00Z)",
"{0}：{1} 应为 UTC 时刻（形如 2026-11-27T16:12:00Z），实为 {2!r}": "{0}: {1} must be a UTC time (like 2026-11-27T16:12:00Z), got {2!r}",
"{0}：{1} 应为一段文字（≤{2} 字）": "{0}: {1} must be a piece of text (at most {2} characters)",
"{0}：{1} 应为整数": "{0}: {1} must be an integer",
"{0}：{1} 引用的 {2} 不存在": "{0}: {1} refers to {2}, which does not exist",
"{0}：{1} 必填": "{0}: {1} is required",
"{0}：{1}（{2}）": "{0}: {1} ({2})",
"{0}：上级 {1} 在「{2}」，它在「{3}」——同一组里才能挂": "{0}: Parent {1} is in \"{2}\", but this one is in \"{3}\" - they can only be linked within the same group",
"{0}：上级绕成了圈（{1}）": "{0}: the Parent chain loops back on itself ({1})",
"{0}：可不填（0）": "{0}: can be left empty (0)",
"{0}：层级超过 {1} 层——拆细到这里就够了，再细的放进正文": "{0}: more than {1} levels deep - splitting this far is enough; put finer detail in the body text",
"{0}：已废弃要写一句为什么（certaintyNote）": "{0}: Retired needs a one-line reason (certaintyNote)",
"{0}：扩展名不允许（只能 {1}）": "{0}: file extension not allowed (only {1})",
"{0}：新增项要带 id": "{0}: a new entry needs an id",
"{0}：短文字入口超过 {1} 字——长的放进文件，入口改成 file": "{0}: a short-text entry is over {1} characters - put long text in a file and change the entry to file",
"{0}：编号 {1!r} 应形如 {2}1": "{0}: ID {1!r} should look like {2}1",
"{0}：缺编号": "{0}: missing ID",
"{0}：网址入口要以 http:// 或 https:// 开头": "{0}: a URL entry must start with http:// or https://",
"{0}；另有 {1} 项更新": "{0}; {1} more update(s)",
"{id} 在做，但还没写「怎么算做好」": "{id} is in progress, but \"Done when\" has not been written",
"{id} 已完成，但没写结果（交付了什么、怎么验的）": "{id} is done, but no Result was written (what was delivered, how it was checked)",
"{must_cap} {id} 所在阶段已做完，还没有任何{works}兑现它——做出来的东西在哪、怎么试？记成{works}": "{must_cap} {id} is in a Phase that is finished, but no {works} fulfil it yet - where is the finished product and how do you try it? Record it as {works}",
"{must_cap} {id} 还没排进计划——拆成条目放进某个迭代": "{must_cap} {id} is not in the Plan yet - break it into Items and put them in an Iteration",
"{personas} {id} 还没有任何{scenarios}——他在什么时候、想做成什么？": "{personas} {id} has no {scenarios} yet - when does this person need it, and what do they want to get done?",
"{scenarios} {id} 还没归纳进任何{cap}——它要求作品 / 工具做到什么？": "{scenarios} {id} is not grouped under any {cap} yet - what does it need the work / tool to do?",
"——{0}从简": " - {0} kept Light",
"——{0}可以不填": " - {0} can be left empty",
"——{0}可以不填；{1}从简": " - {0} can be left empty; {1} kept Light",
"　": "  ",
"　——但先看上面的节奏行：这块也许用不上，问他要不要从简或不填，别直接催着补": "  - But look at the Rhythm line above first: this part may not be needed, so ask whether to go Light or Skip it, rather than pushing the user to fill it in",
"　改了：{0}": "  Changed: {0}",
"、": ", ",
"「{0}」还没补完整，也没碍着往下做": "\"{0}\" is not complete yet, but it is not holding up the work",
"「帮我补充」多了「意见历史」：你提过的意见（处理完的也在）原文与处理说明都在这，能按关键词、状态、时间段筛选": "\"Help me add\" now has \"Feedback history\": the Feedback you gave (including handled ones) is here with the original text and how it was handled, and you can filter by keyword, status, and time range",
"「更新于」按你电脑的时区显示日期": "\"Updated\" now shows the date in your computer's time zone",
"」「": "\", \"",
"〔{0}〕": "[{0}]",
"一批事务": "Batch of tasks",
"下一步：{0}": "Next step: {0}",
"不做": "Skipped",
"不填": "Skip",
"不是 roadbook 请求单（应有 \"roadbook\": \"request\", \"v\": 1）": "Not a roadbook Request slip (it should have \"roadbook\": \"request\", \"v\": 1)",
"不用记会话摘要": "No session summaries needed",
"不要再提：{0}": "Do not suggest again: {0}",
"为什么": "Why",
"也在做": "Also in progress",
"交给 AI 的请求办完后会自己从请求单里消失，并列进下面的历史；请求单和历史都可以收起；左上角「路书」旁多了一个说明：它是什么、现在做不到什么": "Requests handed to the AI disappear from the Request slip by themselves once done and are listed in the history below; both the Request slip and the history can be collapsed; there is also a note next to \"Roadbook\" at the top left: what it is and what it cannot do yet",
"产品设计": "Product design",
"从简": "Light",
"会话 {0}": "Session {0}",
"会话摘要（sessions）用 `rb.py note` 记，不用 set 改 —— 文件一个字节都没改": "The Session summary (sessions) is recorded with `rb.py note`, not edited with set - the file was not changed at all",
"会话摘要：简要——只记决定和还没定的": "Session summary: brief - only decisions and open questions",
"会话摘要：详细——连理由和细节也记": "Session summary: detailed - reasons and details too",
"会话摘要：还没有——这一轮有了决定、做完一段、留了没定的问题，用 `note` 记（第一笔加 --new --title）": "Session summary: none yet - when this round produces a decision, finishes a part, or leaves an open question, record it with `note` (add --new --title for the first entry)",
"会话的要点记进「会话」页": "Key points of each session go in the \"Sessions\" tab",
"会话编号 {0} 重复": "Duplicate session ID {0}",
"作品": "Works",
"作品分成品、阶段版本、组成部分三组显示：原型、草稿、设计稿这些中间产物也能记下来": "Works are shown in three groups: Final, Preview, and Part, so in-between products such as prototypes, drafts, and design mockups can be recorded too",
"作品可以留历史版本：展开「历史版本」就能看到当时的文字、打开当时的副本": "Works can keep Earlier versions: expand \"Earlier versions\" to see the text from back then and open the copy from that time",
"作品有 {0} 件：多半记得太细了——按「会被单独拿去用 / 给人看」分件，总是一起用的算一件": "There are {0} Works: that is probably too fine-grained - split by \"can be used or shown on its own\", and count things that are always used together as one",
"修改记录显示全部、可以滚动，还能按关键词 / 日期 / 版本号筛选；每条带时间（按你电脑的时区显示）": "The Change log shows everything, can be scrolled, and can be filtered by keyword / date / version number; each entry has a time (shown in your computer's time zone)",
"修改记录（log）只由 rb.py 追加，不能用 set 改 —— 文件一个字节都没改": "The Change log (log) is only appended to by rb.py and cannot be edited with set - the file was not changed at all",
"假设与开放问题": "Assumptions and open questions",
"做了": "Done",
"做事": "Getting things done",
"做出来再记": "Record it once it is made",
"做完了，写一句回顾": "Done - write a one-line review",
"做法与口径": "Method and rules",
"先回应用户意见 {0}（针对 {1}）：「{2}」": "First respond to user Feedback {0} (about {1}): \"{2}\"",
"先回应用户意见 {0}：「{1}」": "First respond to user Feedback {0}: \"{1}\"",
"先给我看草稿，点头了再写进去": "Show me a draft first; write it in once I approve",
"先补「{0}」——它还是空的（SKILL.md 访谈表里这一步问什么）": "First fill in \"{0}\" - it is still empty (what to ask at this step is in the SKILL.md interview table)",
"入口找不到了": "Entry point not found",
"共 {0} 个附件（文件夹 {1}/）": "{0} attachment(s) in total (folder {1}/)",
"内容创作": "Content",
"内容多的页签（8 张卡片以上）顶部会出现搜索框，有「还没定 / 有疑问」时还能一键只看它们": "Tabs with a lot of content (8 or more cards) now show a search box at the top, and when there are \"Not decided / In doubt\" entries you can show only those with one click",
"写入前自检不过，什么都没写（文件也没拷）": "Check failed before writing, so nothing was written (the file was not copied either)",
"写入前自检不过，文件一个字节都没改": "Check failed before writing; the file was not changed at all",
"决定": "Decided",
"刚接触这类事：讲白话、多举例": "New to this: plain words, plenty of examples",
"创作": "Creating",
"删了 {0}": "Deleted {0}",
"别帮我打开页面，我自己开": "Don't open the page for me; I'll open it myself",
"到期 {0}": "Due {0}",
"办事": "Task",
"功能": "Feature",
"协作偏好：{0}": "Working preferences: {0}",
"单独定的：{0}": "Set individually: {0}",
"单独调了某些方面的详略": "Adjusted the level of detail for some aspects",
"去掉 {0} 的历史版本「{1}」": "Removed Earlier version \"{1}\" from {0}",
"去掉 {0} 的附件 {1}": "Removed attachment {1} from {0}",
"参与的人": "Participants",
"受阻": "Blocked",
"受阻：{0}": "Blocked: {0}",
"可以": "Could",
"可以设置要不要 AI 帮你打开页面": "You can now choose whether the AI opens the page for you",
"各方面都没有断点：和用户定下一个迭代要做什么（或收口当前阶段）": "No Gaps in any aspect: agree with the user what the next Iteration will do (or close out the current Phase)",
"后面还没有阶段": "There is no Phase after this one",
"回看「{0}」：{1}": "Look back at \"{0}\": {1}",
"在等：{0}": "Waiting for: {0}",
"在等：{0}（到 {1}）": "Waiting for: {0} (until {1})",
"场景": "Scenario",
"基本完整": "Basically complete",
"外壳已换成第 {0} 版，数据原样保留（rev {1}）": "The page shell is now Version {0}; data kept as is (rev {1})",
"外壳已换成第 {0} 版，数据原样保留（rev {1}）。新增了：{2}": "The page shell is now Version {0}; data kept as is (rev {1}). New: {2}",
"外壳是第 {0} 版，技能里已有第 {1} 版 —— `rb.py upgrade` 换新（数据原样保留）": "The page shell is Version {0}, and the skill already has Version {1} - run `rb.py upgrade` to switch (your data is kept as is)",
"外壳是第 {0} 版，比本机技能里的第 {1} 版还新 —— 先更新本机的 roadbook 技能": "The page shell is Version {0}, newer than Version {1} in the skill on this machine - update the local roadbook skill first",
"外壳被改动过（第 {0} 版）：{1}": "The page shell has been modified (Version {0}): {1}",
"外壳里找不到数据岛 <script id=\"rb-data\">（技能自带的 assets/shell.html 坏了）": "Cannot find the data block <script id=\"rb-data\"> in the page shell (the skill's assets/shell.html is broken)",
"外壳：{0}": "Page shell: {0}",
"外壳：第 {0} 版，技能里已有第 {1} 版 —— 跑 `upgrade` 换新（数据不动），并用一句话告诉用户多了什么；下一次写入也会自动换": "Page shell: Version {0}; the skill already has Version {1} - run `upgrade` to switch (data untouched), and tell the user in one sentence what is new; the next write will also switch it automatically",
"外壳：第 {0} 版，技能里已有第 {1} 版（新：{2}） —— 跑 `upgrade` 换新（数据不动），并用一句话告诉用户多了什么；下一次写入也会自动换": "Page shell: Version {0}; the skill already has Version {1} (new: {2}) - run `upgrade` to switch (data untouched), and tell the user in one sentence what is new; the next write will also switch it automatically",
"多了「会话」页签：每次对话的要点、决定、还没定的问题都记在这，能跨会话搜索；「我们怎么配合」里可以选详略（精简 / 标准 / 完整）": "New \"Sessions\" tab: the key points, decisions, and open questions of each conversation are recorded here, searchable across sessions; under \"How we work together\" you can choose the Level of detail (Lean / Standard / Full)",
"媒体创作": "Media",
"存疑": "In doubt",
"存疑的 {0} 等 {1} 条 还没有安排验证": "{1} In doubt item(s), including {0}, have no check planned yet",
"存疑的 {0} 还没有安排验证": "In doubt: {0} has no check planned yet",
"安排与分工": "Schedule and roles",
"完成": "Done",
"完整": "Full",
"小工具": "Small tool",
"左上角「路书」的说明里多了项目主页的地址（GitHub 与 Gitee 镜像）": "The \"Roadbook\" note at the top left now includes the project home page addresses (GitHub and a Gitee mirror)",
"已写入 rev {0}": "Written as rev {0}",
"已写入 rev {0}。新增的画像 / 场景 / 能力是用户的原话：读一遍，需要时和用户确认后再润色": "Written as rev {0}. The new Personas / Scenarios / Capabilities are the user's own words: read them over, and polish them only after checking with the user if needed",
"已删 {0} 的历史版本「{1}」（rev {2}）": "Deleted Earlier version \"{1}\" of {0} (rev {2})",
"已删除 {0}（登记与文件）": "Deleted {0} (record and file)",
"已发布": "Released",
"已处理": "Handled",
"已废弃": "Retired",
"已打开 {0}：{1}": "Opened {0}: {1}",
"已打开（空跑）：{0}": "Opened (dry run): {0}",
"已挂到 {0}：{1}/{2}/{3}（rev {4}）。分享手册时要把 {5}/ 文件夹一起发": "Attached to {0}: {1}/{2}/{3} (rev {4}). When sharing the handbook, send the {5}/ folder along with it",
"已新建 {0}（接着跑 `rb.py open {1}` 帮用户打开；打不开它会给出完整路径）。下一步：从「为什么」开始，只问一个问题（SKILL.md「每次被叫到时」第 0 条）": "Created {0} (next, run `rb.py open {1}` to open it for the user; if it cannot open, it prints the full path). Next step: start from \"Why\" and ask only one question (SKILL.md, \"Every time you are called\", item 0)",
"已用默认浏览器打开：{0}": "Opened in the default browser: {0}",
"已给 {0} 留了第 {1} 个版本「{2}」{3}（rev {4}）": "Kept {0} as version {1} \"{2}\"{3} (rev {4})",
"已给 {0} 留了第 {1} 个版本「{2}」{3}（rev {4}）。分享手册时连 {5}/ 一起发才看得到旧版本": "Kept {0} as version {1} \"{2}\"{3} (rev {4}). When sharing the handbook, send {5}/ along with it, or the earlier version cannot be seen",
"已记进会话摘要 {0}": "Recorded in Session summary {0}",
"已记进会话摘要 {0}（rev {1}）": "Recorded in session summary {0} (rev {1})",
"已过期：{0}": "Overdue: {0}",
"应用": "App",
"应该": "Should",
"开始做 {0}（当前迭代里下一件）": "Start {0} (the next one in the current Iteration)",
"当前": "Current",
"当前迭代：{0}": "Current Iteration: {0}",
"待处理": "Awaiting action",
"待定": "Pending",
"必须": "Must",
"必须办": "Must do",
"必须办的事": "Must-do",
"必须的需求项": "Must-have need",
"快到期：{0}": "Due soon: {0}",
"快照位置已有东西：{0} —— 什么都没写": "Something already exists at the snapshot location: {0} - nothing was written",
"总览会在该细化下一批、远处计划写得太细、或该停下来盘整时给个节奏提示": "The Overview now gives a Rhythm hint when it is time to detail the next batch, when far-off plans are too detailed, or when it is time to stop and take stock",
"总览卡片盒先说已完成几件，再列最近完成、正在做、接下来要做的；迭代多了也会折叠": "The Overview card box first says how many are done, then lists what was done recently, what is in progress, and what is coming next; it folds up when there are many Iterations",
"总览底部多了「我们怎么配合」": "The bottom of the Overview now has \"How we work together\"",
"总览的环上，各方面下面那行「迭代 …」小字改成和别处一致的写法（迭代 1.1）": "On the Overview ring, the small \"Iteration ...\" line under each aspect now uses the same format as elsewhere (Iteration 1.1)",
"总览的计划区块成了卡片盒：点阶段换迭代、点迭代换条目，都不离开总览": "New \"Works\" tab: where the things you made are, how to try them, and how far along they are, all on one page",
"想法": "Ideas",
"意见": "Feedback",
"成品": "Final",
"成果": "Outcomes",
"打开失败（{0}）": "Failed to open ({0})",
"打开浏览器失败（{0}）": "Failed to open the browser ({0})",
"扩展名 .{0} 不允许（只能 {1}）—— 什么都没写": "Extension .{0} is not allowed (only {1}) - nothing was written",
"找不到会话 {0}（现有：{1}）": "Session {0} not found (existing: {1})",
"找不到作品 {0}（`outline` 列出全部作品）": "No Work {0} found (`outline` lists all Works)",
"找不到作品 {0}（`outline` 列出全部作品）—— 什么都没写": "No Work {0} found (`outline` lists all Works) - nothing was written",
"找不到可挂附件的编号 {0}（画像 / 旅程 / 场景 / 需求项 / 约束 / 设计 / 计划条目才能挂）—— 什么都没写": "No ID {0} that can take attachments (only Personas / Journeys / Scenarios / Needs / Constraints / Design / plan Items can) - nothing was written",
"找不到编号 {0} —— 什么都没写": "No ID {0} found - nothing was written",
"找不到编号 {0}（`outline` 列出全部编号）": "No ID {0} found (`outline` lists all IDs)",
"技术": "Technical",
"技术设计": "Technical design",
"把「{0}」补完整——起了个头，还没到基本完整（判据见 SKILL.md「每次被叫到时」第 6 条）": "Complete \"{0}\" - it has only been Started, not yet Basically complete (criteria in SKILL.md, \"Every time you are called\", item 6)",
"提醒：上一笔会话摘要之后又写了 {0} 次——有了决定、做完一段、留了没定的问题，就记一笔：`rb.py note <文件> --decide / --did / --open \"…\" [--ref 编号]`（新对话的第一笔加 --new --title）": "Warning: {0} writes since the last session summary - when something is decided, a stretch of work is done, or a question is left open, record it: `rb.py note <file> --decide / --did / --open \"…\" [--ref ID]` (for the first entry of a new conversation add --new --title)",
"提醒：第 {0} 项已经处理过，跳过（同一张请求单交了两次）": "Warning: item {0} was already handled; skipped (the same Request slip was submitted twice)",
"提醒：请求单基于 rev {0}，文件已是 rev {1}（请求只做新增，照常落盘）": "Warning: the Request slip is based on rev {0}, but the file is now rev {1} (requests only add things, so it is saved as usual)",
"提醒：这本路书还没有会话摘要——有了决定、做完一段、留了没定的问题，就记一笔：`rb.py note <文件> --decide / --did / --open \"…\" [--ref 编号]`（新对话的第一笔加 --new --title）": "Warning: this roadbook has no session summary yet - when something is decided, a stretch of work is done, or a question is left open, record it: `rb.py note <file> --decide / --did / --open \"…\" [--ref ID]` (for the first entry of a new conversation add --new --title)",
"摘要怎么记：{0}": "How to record a summary: {0}",
"摘要落后：上一笔之后又写了 {0} 次文件——这一轮有了决定或做完一段，先 `note` 记一笔": "Summary behind: the file has been written {0} time(s) since the last entry - if this round produced a decision or finished a part, record it with `note` first",
"改了 {0}": "Changed {0}",
"改了 {0} 的 {1}": "Changed {1} of {0}",
"改了协作偏好": "Changed working preferences",
"改协作偏好：{0}": "Changed Working preferences: {0}",
"改名了：「造物手册」现在叫「路书」（roadbook）。内容和用法都不变，文件名不用改；以后请 AI 跑的脚本叫 rb.py": "Renamed: \"Buildbook\" is now called \"Roadbook\". Content and usage are unchanged and file names don't need to change; the script you ask the AI to run is now called rb.py",
"改进": "Improvement",
"数据岛不是合法 JSON：第 {0} 行第 {1} 列 {2}": "The data block is not valid JSON: line {0}, column {1}: {2}",
"数据岛里出现了原样的 `</`，会截断 <script>（只能经 rb.py 写入，它会转义成 `<\\/`）": "The data block contains a raw `</`, which would cut off the <script> (write only through rb.py, which escapes it to `<\\/`)",
"数据岛顶层应是一个对象": "The top level of the data block must be an object",
"数据自检不过，先 check 修好再看状态": "Data check failed; run check and fix it before looking at the status",
"数据自检不过，先修数据再升级外壳": "Data check failed; fix the data before upgrading the page shell",
"整体": "Overall",
"文件缺失": "File missing",
"新增 {0}：{1}": "Added {0}: {1}",
"新增 {0}：{1}（丢弃未知字段 {2}）": "Added {0}: {1} (dropped unknown fields {2})",
"新增{0} {1}": "Added {0} {1}",
"新增「作品」页签：做出来的东西在哪、怎么试、做到哪一步，一页看清": "The Blueprint ring has an eighth bead, \"Works\": what you made is on the ring too, and you get a reminder about Must needs not yet fulfilled when a Phase is done",
"新增意见 {0}": "Added Feedback {0}",
"新增意见 {0}（针对 {1}）": "Added Feedback {0} (about {1})",
"新建手册": "New handbook",
"方案": "Approach",
"旁边没有 {0}：打开着的页面不会自动刷新——下一次写入或 `rb.py upgrade` 会补上": "There is no {0} next to the file: an open page will not refresh by itself - the next write or `rb.py upgrade` will add it",
"旅程": "Journey",
"无": "None",
"时期：{0}": "Period: {0}",
"最在意：{0}": "Cares most about: {0}",
"最好办": "Should do",
"最近会话：{0}「{1}」（更新于 {2}，共 {3} 次）": "Latest session: {0} \"{1}\" (updated {2}; {3} session(s) in total)",
"最近会话：{0}「{1}」（更新于 {2}，共 {3} 次）——{4}": "Latest session: {0} \"{1}\" (updated {2}; {3} session(s) in total) - {4}",
"最近修改：rev {0}（{1}）{2}": "Last changed: rev {0} ({1}) {2}",
"有": "Has content",
"有 {0} 条用户意见未处理：{1} —— 处理后把 status 改成 done 并写 reply": "{0} piece(s) of user feedback not yet handled: {1} - once handled, set status to done and write a reply",
"有{cap}了，还没有{g_product}——用户打开后看到什么、怎么用？": "There is a {cap} now, but no {g_product} yet - what does the user see after opening it, and how do they use it?",
"有{cap}了，还没有{g_tech}——用什么做出来？先找最省的路": "There is a {cap} now, but no {g_tech} yet - what will it be made with? Look for the cheapest route first",
"有存疑的地方，排一条梳理去验证": "Something is in doubt: schedule a Groundwork item to check it",
"有的方面也许用不上：问他要不要从简或不填": "Some aspects may not be needed: ask whether to go Light or Skip them",
"有空办": "If time allows",
"未开始": "Not started",
"本阶段动过：{0}": "Touched in this Phase: {0}",
"条目": "Items",
"条目 {0}": "Item {0}",
"条目可以写期限、谁来办、在等什么：快到期和过期的排在最前，等别人回复的不再显示成「卡住了」；附件可以挂 PDF 和文本": "Items can have a Due date, an Owner, and what they are Waiting for: those due soon or Overdue come first, and items waiting for others to reply no longer show as \"stuck\"; attachments can be PDFs and text files",
"条目编号 {0!r} 应形如 st1（要做的事）或 is1（问题）": "Item ID {0!r} should look like st1 (things to do) or is1 (problems)",
"标了 {0} 条已定": "Marked {0} item(s) as decided",
"标准": "Standard",
"标签清洗后是空的 —— 什么都没写": "The label is empty after cleaning - nothing was written",
"梳理": "Groundwork",
"概括：{0}": "Summary: {0}",
"概述": "Summary",
"没有打开：{0} 的入口找不到了：{1}": "Not opened: the entry for {0} can no longer be found: {1}",
"没有打开：{0}。网址：{1}": "Not opened: {0}. URL: {1}",
"没有打开：{0}。请用户在自己能看到的电脑上双击这个文件：{1}（文件要是同步到了他的电脑上，到对应的文件夹里找同名文件）": "Not opened: {0}. Ask the user to double-click this file on a computer they can see: {1} (if the files are synced to their computer, look for the file with the same name in the matching folder)",
"没有打开：{0}。请用户在自己能看到的电脑上打开：{1}（文件要是同步到了他的电脑上，到对应的文件夹里找）": "Not opened: {0}. Ask the user to open it on a computer they can see: {1} (if the files are synced to their computer, look in the matching folder)",
"没有打开：协作偏好写着「别帮我打开页面」。路径：{0}": "Not opened: Working preferences say \"do not open pages for me\". Path: {0}",
"没有要记的：至少给一个 --decide / --did / --open / --resolve / --title / --summary（或 --new 新开一次会话）": "Nothing to record: give at least one of --decide / --did / --open / --resolve / --title / --summary (or --new to start a new session)",
"没有还没定的问题": "No open questions",
"活动或出行": "Event or trip",
"流程": "Process",
"源文件 {0} 不存在 —— 什么都没写": "Source file {0} does not exist - nothing was written",
"熟手：说重点就行": "Experienced: just the key points",
"用户": "Users",
"画像": "Persona",
"目标": "Goals",
"目标：{0}": "Goal: {0}",
"直接写进去，事后告诉我": "Write it in directly and tell me afterwards",
"直接给推荐": "Just give me a recommendation",
"相关的人": "People involved",
"确定": "Settled",
"积了 {0} 个断点": "{0} Gap(s) have piled up",
"空": "Empty",
"第 {0} 个 op 应为对象": "Op {0} should be an object",
"第 {0} 个 op：rid 应为不超过 {1} 个字符的文字": "Op {0}: rid should be text of at most {1} characters",
"第 {0} 个 op：to 应为 {1} 之一": "Op {0}: to should be one of {1}",
"第 {0} 个 op：{1}": "Op {0}: {1}",
"第 {0} 个 op：{1} 应为 {2} 或空": "Op {0}: {1} should be {2} or empty",
"第 {0} 个 op：{1} 应为文字列表": "Op {0}: {1} should be a list of text",
"第 {0} 个 op：不认识的 op {1!r}（只有 add / feedback / prefs）": "Op {0}: unknown op {1!r} (only add / feedback / prefs)",
"第 {0} 个 op：协作偏好一项都没给": "Op {0}: no Working preferences were given",
"第 {0} 个 op：意见内容是空的": "Op {0}: the Feedback is empty",
"第 {0} 个 op：技术设计要带一句白话摘要（summary）": "Op {0}: Technical design needs a plain-language summary (summary)",
"第 {0} 个 op：补充「为什么」要有 field（background / goals / nonGoals）和 text": "Op {0}: adding to \"Why\" needs a field (background / goals / nonGoals) and text",
"等待中：{0}（在等：{1} · 到 {2}）": "Waiting: {0} (waiting for: {1} · until {2})",
"等待中：{0}（在等：{1}）": "Waiting: {0} (waiting for: {1})",
"等的日子到了：{0}": "Waiting date has arrived: {0}",
"简要——只记决定和还没定的问题，一次对话两三条，不挂细节": "Brief - only decisions and open questions, two or three per conversation, no details attached",
"类型：{0}（{1}类）· 详略：{2}": "Type: {0} ({1}) · Level of detail: {2}",
"精简": "Lean",
"系统没找到默认浏览器": "No default browser was found on the system",
"约束": "Constraints",
"组成部分": "Part",
"给 {0} 写了回顾": "Wrote a Review for {0}",
"给 {0} 挂附件「{1}」": "Attaching \"{1}\" to {0}",
"给 {0} 留了一个版本「{1}」": "Kept a copy of {0} as \"{1}\"",
"给几个选项我来挑": "Give me a few options to choose from",
"继续做 {0}（当前迭代里进行中的）": "Continue with {0} (in progress in the current Iteration)",
"编号 {0} 重复（{1} 与 {2}）": "Duplicate ID {0} ({1} and {2})",
"缺陷": "Bug",
"网址入口没法存下网页本身：给一个带版本的地址（--ref https://…/v1），或用 `rb.py attach add` 给这件作品挂一张截图 —— 什么都没写": "A URL entry cannot store the web page itself: give an address that includes a version (--ref https://…/v1), or use `rb.py attach add` to attach a screenshot to this Work - nothing was written",
"背景": "Background",
"能用": "Usable",
"至少 {0:,} 个文件": "At least {0:,} files",
"节奏：{0}（{1}）——{2}": "Rhythm: {0} ({1}) - {2}",
"草稿": "Draft",
"蓝图环多了第八珠「作品」：做出来的东西也在环上，阶段做完还没兑现的必须需求会提醒": "The Plan section of the Overview is now a card box: click a Phase to switch Iterations, click an Iteration to switch Items, all without leaving the Overview",
"蓝图里的条目可以标「还没定」「有疑问」「已废弃」（废弃的收在每页底部）；计划条目可以分类型（功能 / 技术 / 梳理……）": "Blueprint entries can be marked \"Not decided\", \"In doubt\", or \"Retired\" (retired ones are collected at the bottom of each page); Plan items can have a type (Feature / Technical / Groundwork, etc.)",
"补充为什么（{0}）：{1}": "Added to Why ({0}): {1}",
"要办成的事": "Things to get done",
"要回应：意见 {0}": "To respond to: Feedback {0}",
"要给这一版起个名字：--label 试用版1 —— 什么都没写": "Give this version a name: --label Trial1 - nothing was written",
"计划": "Plan",
"计划已做完 {0} 条": "{0} plan Item(s) done",
"计划已有 {0} 个条目：考虑升级到 minipm（看板 + CLI 校验）": "The plan already has {0} Items: consider upgrading to minipm (board + CLI checks)",
"计划里的阶段和迭代也能点开看目标、怎么算做完、回顾；页面自己刷新后筛选和展开的地方保持原样；改「我们怎么配合」只交改动的那一项，会话摘要可选简要 / 详细": "Phases and Iterations in the Plan can also be opened to see the Goal, Done when, and Review; after the page refreshes itself, filters and expanded areas stay as they were; changing \"How we work together\" sends only the item that changed, and the Session summary can be Brief / Detailed",
"计划页的状态筛选改成一排可多选的按钮（带条数），还有「只看没做完」一键选中": "The status filter on the Plan page is now a row of multi-select buttons (with counts), plus a one-click \"Only unfinished\" option",
"计划页签可以选显示到阶段 / 迭代 / 条目，每个阶段和迭代能单独收起，还能按类型、状态、关键词筛选，附带统计": "The Plan tab can show down to Phases / Iterations / Items; each Phase and Iteration can be collapsed on its own, and you can filter by type, status, and keyword, with statistics included",
"认真做": "Thorough",
"设计": "Design",
"该停下来盘整了": "Time to take stock",
"该细化下一批了": "Time to detail the next batch",
"详略改为「{0}」": "Level of detail changed to \"{0}\"",
"详略：完整——每个方面都认真做": "Level of detail: Full - every aspect done thoroughly",
"详略：标准——按项目类型来": "Level of detail: Standard - follows the project type",
"详略：精简——只留为什么、要做的事、计划": "Level of detail: Lean - only Why, things to do, and Plan",
"详细——决定、做了什么、还没定的都记，带上理由和被放弃的选项（--detail）": "Detailed - decisions, what was done, and open questions, with reasons and discarded options (--detail)",
"请求单里没有 ops": "The Request slip has no ops",
"请求的回执（requests）只由 `rb.py apply` 记，不能用 set 改 —— 文件一个字节都没改": "Request receipts (requests) are only recorded by `rb.py apply` and cannot be edited with set - the file was not changed at all",
"读不了 {0}：{1}": "Cannot read {0}: {1}",
"读不了请求 / 补丁：{0}": "Cannot read the request / patch: {0}",
"起了个头": "Started",
"起步期（搭蓝图：{0} / {1} 基本完整）": "Setup period (Building the blueprint: {0} / {1} Basically complete)",
"路径 {0}：{1} 不是对象或数组": "Path {0}: {1} is not an object or an array",
"路径 {0}：找不到编号 {1}": "Path {0}: no ID {1} found",
"路径 {0}：没有 {1}": "Path {0}: no {1}",
"路径 {0}：父级不是对象或数组": "Path {0}: the parent is not an object or an array",
"边界与非目标": "Scope and non-goals",
"过程": "Process",
"还没定": "Open",
"还没定的 {0} 条：": "{0} open item(s):",
"还没定的 {0} 条：{1}": "{0} Open item(s): {1}",
"还没定的 {0} 条：{1}……（`sessions --open` 看全部）": "{0} Open item(s): {1}... (`sessions --open` shows all)",
"还没有会话摘要（`rb.py note <文件> --decide / --did / --open \"…\"` 记第一笔）": "No session summaries yet (record the first one with `rb.py note <file> --decide / --did / --open \"…\"`)",
"还没记（用户说起希望怎么配合时，记进 prefs）": "Not recorded yet (when the user says how they would like to work together, record it in prefs)",
"这个文件的外壳是第 {0} 版，比本机技能里的第 {1} 版还新 —— 不降级；先更新本机的 roadbook 技能": "The page shell of this file is Version {0}, newer than Version {1} in the skill on this machine - no downgrade; update the local roadbook skill first",
"这台机器没有图形界面": "This machine has no graphical interface",
"这张请求单里的每一项都已经处理过了，没有新的要写": "Every item in this Request slip was already handled; there is nothing new to write",
"这是经 SSH 连过来的会话，浏览器会开在远程那台机器上，你看不见": "This is a session connected over SSH; the browser would open on the remote machine, where you cannot see it",
"进行中": "In progress",
"远处的迭代写得太细了": "Far-off Iterations are too detailed",
"迭代": "Iterations",
"迭代 {0}": "Iteration {0}",
"迭代 {0} 开始 {1} 天了还没做完": "Iteration {0} started {1} day(s) ago and is not done yet",
"迭代 {0}「{1}」做完了，还没写回顾": "Iteration {0} \"{1}\" is done but its review has not been written yet",
"迭代 {0}「{1}」还没开始，已写了 {2} 条、每条都有验收": "Iteration {0} \"{1}\" has not started; {2} Item(s) written, each with a \"Done when\"",
"迭代和阶段做完时会提醒写一句回顾，计划页在标题下显示回顾": "When an Iteration or Phase is done, you are reminded to write a one-line Review, and the Plan page shows the Review under the title",
"迭代期（蓝图已立）": "Iteration period (blueprint in place)",
"迭代的序号改成带阶段的写法：阶段 2 里的第一个迭代是「迭代 2.1」。序号只表示现在排在哪，调了顺序会跟着变": "Iteration numbers now include the Phase: the first Iteration in Phase 2 is \"Iteration 2.1\". The number only shows the current position, so it changes when the order changes",
"迭代跨阶段连续编号；页面外壳会随 AI 的下一次修改自动升级": "Iterations are numbered continuously across Phases; the page shell upgrades itself the next time the AI makes a change",
"配置": "Setup",
"阶段": "Phases",
"阶段 {0}": "Phase {0}",
"阶段 {0} 已完成 {1} / {2}": "Phase {0}: {1} / {2} done",
"阶段 {0} 有 {1} / {2} 条受阻或放弃": "Phase {0} has {1} / {2} Items blocked or dropped",
"阶段 {0} 还没有迭代或条目": "Phase {0} has no Iterations or Items yet",
"阶段 {0}「{1}」也做完了，还没写回顾": "Phase {0} \"{1}\" is done too, but its review has not been written yet",
"阶段 {0}（{1}）{2}：{3} {4}/{5}": "Phase {0} ({1}) {2}: {3} {4}/{5}",
"阶段版本": "Preview",
"附件 {0} 有 {1:.1f} MB，超过 {2} MB —— 手册要连文件夹一起发，建议压小": "Attachment {0} is {1:.1f} MB, over {2} MB - the handbook is shared together with its folder, so consider making it smaller",
"附件总量 {0:.1f} MB，超过 {1} MB —— 分享会很重": "Attachments total {0:.1f} MB, over {1} MB - sharing will be heavy",
"需回看": "Needs review",
"需求": "Needs",
"需求项": "Need",
"需求项、设计、作品可以分层（最多三层）：子条目缩进在上级里，第三层默认收起": "Needs, Design, and Works can be layered (up to three levels): sub-items are indented under their Parent, and the third level is collapsed by default",
"需要时帮我打开页面": "Open the page for me when needed",
"非功能需求": "Quality requirements",
"页面和脚本的输出可以是英文了：项目文件里记着用哪种语言，建手册时由 AI 按你说话的语言定": "The page and script output can now be in English: the project file records which language to use, and the AI picks it from the language you speak when creating the handbook",
"页面外壳和技能自带的不一样（多半是云端空间 / 资料库存取时给页面加了标记，也可能被手改过）：数据没事，下一次写入会自动换回原样，或跑 `rb.py upgrade`": "The page shell differs from the one that comes with the skill (most likely the page was marked when a cloud space / library stored or fetched it, or it was edited by hand): your data is fine, and the next write will switch it back automatically, or run `rb.py upgrade`",
"页面开着时，AI 改了文件会自己刷新": "While the page is open, it refreshes by itself when the AI changes the file",
"页面请求单：{0}": "Page Request slip: {0}",
"顶部显示现在是起步期还是迭代期；「全貌」改叫「蓝图」；点「第 N 版」看每版改了什么；阶段 / 迭代带编号，点阶段看它的迭代": "The top now shows whether you are in the Setup period or the Iteration period; \"Overview\" is now called \"Blueprint\"; click \"Version N\" to see what changed in each version; Phases / Iterations now have numbers, and clicking a Phase shows its Iterations",
"项目": "Project",
"项目可以是「做成一件事」了（一批事务、活动或出行）：这类项目换一套叫法，用不上的页签收进「更多」，不再催着补": "A project can now be \"getting something done\" (a batch of tasks, an event or trip): these projects use a different set of terms, and tabs they don't need are tucked into \"More\" and no longer nagged about",
"项目名改为「{0}」": "Project name changed to \"{0}\"",
"（{0}）": " ({0})",
"（全部清空）": "(cleared all)",
"（存了当时的文字）": " (saved the text as it was)",
"（已写回顾）": " (review written)",
"（已在 {0} 定了）": "(decided in {0})",
"（引用 {0}）": " (refers to {0})",
"（无扩展名）": "(no extension)",
"（没写说明）": "(no note)",
"（没有）": "(none)",
"（读不出）": "(unreadable)",
"（页面升级到第 {0} 版）": " (page upgraded to Version {0})",
"（页面升级到第 {0} 版：{1}）": " (page upgraded to Version {0}: {1})",
"（顺手把页面外壳换回了原样：它在存取时被改过，数据没动）": " (also switched the page shell back to the original: it was altered during storage or fetching; your data was not touched)",
"，以便{0}": ", so that {0}",
"：{0}/{1}": ": {0}/{1}",
"；": "; ",
"；叫法见各行": "; see each line for the names"
}""")
# i18n-en-end


def main(argv=None):
    set_lang("zh")
    try:
        _main(argv)
    finally:
        set_lang("zh")  # 本次命令读过英文项目也不留到下一次


def _main(argv=None):
    fix_console()
    ap = argparse.ArgumentParser(prog="rb.py", description="roadbook 路书维护脚本")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("file"); p.add_argument("--name", required=True)
    p.add_argument("--kind", default="other"); p.add_argument("--one-liner", default="")
    p.add_argument("--lang", default="zh", choices=LANGS, help="手册的语言（页面与脚本输出用）：zh 中文〔缺省〕/ en 英文；写进 meta.lang")
    p.set_defaults(fn=cmd_init)
    p = sub.add_parser("show"); p.add_argument("file"); p.add_argument("id"); p.set_defaults(fn=cmd_show)
    p = sub.add_parser("snapshot", help="给作品留一个历史版本（st42）"); p.add_argument("file"); p.add_argument("id")
    p.add_argument("--label", default=""); p.add_argument("--ref", default=""); p.add_argument("--note", default="")
    p.add_argument("--rm", type=int, default=0, help="删掉第 n 个历史版本（连快照文件）"); p.set_defaults(fn=cmd_snapshot)
    p = sub.add_parser("open"); p.add_argument("file"); p.add_argument("id", nargs="?", default="", help="作品编号（W1…）：打开这件作品的入口")
    p.add_argument("--force", action="store_true"); p.set_defaults(fn=cmd_open)
    p = sub.add_parser("status"); p.add_argument("file"); p.add_argument("--json", action="store_true"); p.set_defaults(fn=cmd_status)
    for name, fn in [("check", cmd_check), ("upgrade", cmd_upgrade), ("outline", cmd_outline)]:
        p = sub.add_parser(name); p.add_argument("file"); p.set_defaults(fn=fn)
    p = sub.add_parser("apply"); p.add_argument("file"); p.add_argument("request"); p.set_defaults(fn=cmd_apply)
    p = sub.add_parser("set"); p.add_argument("file"); p.add_argument("patch")
    p.add_argument("--msg", default="", help="这一版改了什么（一句白话，记进修改记录；不写就按补丁自动生成）"); add_note_args(p); p.set_defaults(fn=cmd_set)
    p = sub.add_parser("note", help="记一笔会话摘要：决定 / 做了什么 / 还没定的问题（st61）"); p.add_argument("file"); add_note_args(p); p.set_defaults(fn=cmd_note)
    p = sub.add_parser("sessions", help="读会话摘要"); p.add_argument("file"); p.add_argument("id", nargs="?", default="")
    p.add_argument("--all", action="store_true", help="每次会话都展开"); p.add_argument("--open", dest="open_only", action="store_true", help="只列还没定的问题")
    p.set_defaults(fn=cmd_sessions)
    p = sub.add_parser("attach"); asub = p.add_subparsers(dest="acmd", required=True)
    q = asub.add_parser("add"); q.add_argument("file"); q.add_argument("id"); q.add_argument("source")
    q.add_argument("--label", default=None); q.set_defaults(fn=cmd_attach_add)
    q = asub.add_parser("rm"); q.add_argument("file"); q.add_argument("id"); q.add_argument("name"); q.set_defaults(fn=cmd_attach_rm)
    q = asub.add_parser("ls"); q.add_argument("file"); q.set_defaults(fn=cmd_attach_ls)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
