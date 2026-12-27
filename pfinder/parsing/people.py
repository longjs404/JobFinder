"""从招聘原文中识别 PI / 联系人 / HR（规则法，可解释、不编造）。

思路：
1. 找“线索”：称谓（Prof./Dr./dr. ir.）、导师线索（supervised by / group of / X's lab / PI:）、
   联系线索（contact / enquiries to / for more information ...）。
2. 从线索后逐词扫描人名（支持缩写 W.W.、连字符、van der 等姓氏前缀、带重音字母），
   遇到机构词/普通小写词即停止，避免把 “Utrecht University” 吞进人名。
3. 结合上下文判断角色：pi / co_pi / contact / hr / mentioned，并关联附近邮箱。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..util import norm_name, one_line, strip_accents

UP = "A-ZÀ-ÖØ-ÞĀĂĄĆČĎĐĒĘĚĞĪŁŃŇŌŐŒŘŚŞŠŢŤŪŮŰŹŻŽ"
LO = "a-zß-öø-ÿāăąćčďđēęěğīıłńňōőœřśşšţťūůűźżž"
NAME_WORD = re.compile(rf"^(?:[{UP}][’'])?[{UP}][{LO}]+(?:[{UP}][{LO}]+)?(?:[-'’][{UP}]?[{LO}]+(?:[{UP}][{LO}]+)?)*$")
INITIAL = re.compile(rf"^(?:[{UP}]\.(?:-?[{UP}]\.)*)$")
PARTICLES = {"van", "von", "der", "den", "de", "del", "della", "di", "da", "du", "dos", "das", "le",
             "la", "ter", "ten", "zu", "af", "al", "bin", "el", "op", "t", "'t", "vom", "zur"}

HONORIFIC = re.compile(
    r"(?<![A-Za-z])(?:(?:Univ\.-|apl\.\s?|Assoc(?:iate)?\.?\s+|Asst\.?\s+|Assistant\s+|Associate\s+|"
    r"Full\s+|Emeritus\s+)?(?:Prof(?:essor)?|prof)\.?(?:\s+(?:Dr|dr|DR)\.?)?(?:\s+(?:ir|ing|habil)\.?)?"
    r"|(?:PD\s+)?(?:Dr|dr|DR)\.?(?:\s?-?Ing\.)?(?:\s+(?:ir|habil|rer\.\s?nat)\.?)?"
    r"|(?:Mr|Ms|Mrs|Mx)\.?)(?=\s+[A-Z" + UP[3:] + r"])")

SUP_CUE = re.compile(
    r"(?:supervised by|co-?supervised by|under the (?:supervision|guidance|direction|mentorship|leadership) of|"
    r"(?:main |primary )?supervisors?(?: (?:is|are|will be))?\s*[:\-]?|principal investigators?(?: (?:is|are))?\s*[:\-]?|"
    r"\bPIs?\s*[:\-]|project (?:leader|lead|PI)\s*[:\-]?|led by|headed by|directed by|"
    r"in (?:the )?(?:research )?(?:group|lab|laboratory|team|section|chair) of|"
    r"join(?:ing)? (?:the )?(?:research )?(?:group|lab|team) of|"
    r"work(?:ing)? (?:closely )?(?:together )?with|hosted by|mentored by|advis(?:ed|or)\s*(?:by|:)|mentor\s*:|"
    r"in collaboration with|together with|report(?:ing)? to)\s+", re.I)

CONTACT_CUE = re.compile(
    r"(?:contact(?: person)?s?\s*[:\-]|please contact|contact\s+|for (?:further|more|additional) "
    r"(?:information|details)[^.\n]{0,80}?(?:contact|write to|e-?mail|reach out to|please contact)\s*|"
    r"(?:informal )?(?:enquiries|inquiries|questions)[^.\n]{0,80}?(?:to|contact|with|directed to|addressed to)\s+|"
    r"can be obtained from|reach out to|write to|ansprechpartner(?:in)?\s*[:\-]?|"
    r"(?:send|submit|e-?mail|address)\s+(?:your\s+|the\s+)?(?:application|cv|documents|materials|enquiries)"
    r"[^.\n]{0,50}?\s+to\s+|"
    r"meer informatie[^.\n]{0,40}?bij|kontakt\s*[:\-]?|kontaktperson\s*[:\-]?)\s*", re.I)

POSSESSIVE = re.compile(r"[’']s\s+(?:research\s+)?(?:group|lab|laboratory|team)\b")

HR_CONTEXT = re.compile(
    r"\b(HR|human resources?|recruit(?:ment|er|ing) (?:officer|advisor|adviser|team|consultant)|"
    r"personnel (?:department|office)|administrative (?:questions|matters)|application (?:process|procedure|system|portal)|"
    r"technical (?:questions|problems|issues)|personalabteilung|personalwesen|secretar(?:y|iat)|"
    r"hr[- ]advis[eo]r|hr[- ]officer|talent acquisition|recruitment portal)\b", re.I)

STOP_TOKENS = {
    w.lower() for w in """
University Universiteit Universität Universitat Université Universidad Università Institute Institut
Instituut Department Dept Faculty School College Centre Center Centrum Laboratory Lab Labs Group Groups
Research Science Sciences Engineering Environmental Environment Earth Water Climate Data Machine Learning
Deep Hydrology Hydrological Geography Geosciences Geoscience Program Programme Project Projects Office Team
Division Section Unit National International European American Royal Society Foundation Council Agency
Ministry Survey Service Services Apply Application Applications Position Positions Postdoc Postdoctoral Fellow
Fellowship Professor Professorship Doctor Contact Information Email Mail Phone Tel Telephone Website Homepage
Address Street Road Avenue Campus Building Room North South East West New United Kingdom States Netherlands
Germany Switzerland Sweden Denmark Norway Finland Austria France Spain Italy Belgium Canada Australia Zealand
China Tibetan Plateau High Mountain Mountains Asia Alps Himalaya Himalayas Arctic Antarctic Greenland Europe
Horizon ERC NSF NERC UKRI  Curie Skłodowska Curie MSCA Helmholtz  Planck Leibniz January February
March April May June July August September October November December Monday Tuesday Wednesday Thursday Friday
Saturday Sunday The This That These Those Our Your We You They He She His Her Their It Its In On At For With
And Or Of To By From As An A If All Any Please Further More Questions Enquiries Inquiries Applicants
Candidates Candidate Successful Requirements Qualifications Responsibilities Duties Salary Benefits Deadline
Closing Date Start Starting Location Employer Job Vacancy Vacancies Details Description Offer Offers Highlights
About Overview Summary Key Main Senior Junior Lead Leader Head Chair Director Coordinator Manager Officer
Assistant Associate Full Emeritus Visiting Adjunct Lecturer Reader Scientist Researcher Engineer Technician
PhD MSc BSc Master Bachelor Doctoral Student Students Studies Study Model Models Modelling Modeling Remote
Sensing Global Change Impact Impacts Risk Flood Floods Drought Droughts Permafrost Snow Glacier Glaciers Ice
River Rivers Catchment Catchments Basin Basins Lake Lakes Ocean Oceans Sea  Surface Soil Moisture Carbon
Cycle Energy Systems System Analysis Hub Network Initiative Consortium Partner Partners Department’s Group’s
 Grants Award Awards Prize Fund Funding Funded Call Calls Programmes Track Tenure Topic Topics Area Areas
 Fields Discipline Disciplines Workshop Conference Journal Nature Science Academy Academic Education
Doctoral Graduate Postgraduate Undergraduate Online Portal Link Click Here Read View Share Save Login Sign
Register Us Log Me Form Page Via Cookie Cookies Privacy Policy Terms Conditions Copyright Rights Reserved Dr Prof Mr Ms Mrs Phd
Hydro Hydrometeorology Meteorology Atmospheric Physics Chemistry Biology Ecology Geology Mathematics
Statistics Computer Computing Informatics Artificial Intelligence Applied Natural Social Human Humanities
Technology Technologies Technical Polytechnic Politecnico Hochschule Tech  Maximilians Karlsruhe
Swiss Federal Delft Wageningen Utrecht Zurich Zürich Lausanne Oxford Cambridge Bristol Copenhagen Stockholm
Uppsala  Vienna Wien Munich München Berlin Potsdam Hamburg Bonn Leipzig Grenoble Paris Toulouse Montpellier
Barcelona Madrid Bologna Milan Padova Ghent Leuven Amsterdam Leiden Groningen Twente Eindhoven  Basel Geneva
Davos Edinburgh Glasgow Leeds Manchester London Imperial Reading Exeter Newcastle Southampton Birmingham 
Toronto Waterloo Vancouver Montreal Calgary Saskatoon Boulder Seattle Princeton Stanford Berkeley  
Tucson  Urbana Ithaca Boston Chicago Michigan Pennsylvania Colorado Arizona California Texas 
""".split()
}
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_TOKEN = re.compile(r"\s*([^\s,;:()\[\]<>\"“”/|•·]+)")
_INST_AFTER = re.compile(r"^\s*(?:University|Universit|Institute|Institut|College|School|Centre|Center|"
                         r"Polytechnic|Hochschule|Research Centre|Lab)", re.I)


@dataclass
class Cand:
    name: str
    prefix: str = ""
    roles: dict = field(default_factory=dict)   # role -> best score
    evidence: list = field(default_factory=list)
    emails: list = field(default_factory=list)
    mentions: int = 0
    partial: bool = False


def _scan_name(text: str, pos: int, extra_stop: set[str]) -> tuple[str, int]:
    """从 pos 开始逐词扫描人名。返回 (人名, 结束位置)。"""
    toks: list[str] = []
    end = pos
    i = pos
    for _ in range(7):
        m = _TOKEN.match(text, i)
        if not m:
            break
        raw = m.group(1)
        possessive = bool(re.search(r"[’']s$", raw))
        if possessive:
            raw = raw[:-2]
        tok = raw.rstrip(".’'") if not INITIAL.match(raw) else raw
        trailing_dot = raw.endswith(".") and not INITIAL.match(raw)
        low = tok.lower()
        if INITIAL.match(raw) or (len(raw) == 2 and raw[1] == "." and raw[0].isupper()):
            toks.append(raw)
        elif low in PARTICLES and toks:
            toks.append(low)
        elif NAME_WORD.match(tok) and low not in STOP_TOKENS and low not in extra_stop:
            # 下一个词是 University/Institute：当前词多半是城市名
            if toks and _INST_AFTER.match(text[m.end():m.end() + 30]):
                break
            toks.append(tok)
        else:
            break
        i = m.end()
        end = i
        if trailing_dot or possessive:  # 句末 / 所有格
            break
        # 人名后紧跟逗号/括号即结束
        if text[i:i + 1] in (",", "(", ";", ":"):
            break
    while toks and (toks[-1].lower() in PARTICLES or INITIAL.match(toks[-1])):
        toks.pop()
    if not toks:
        return "", pos
    if len(toks) > 4:
        toks = toks[:4]
    return " ".join(toks), end


def _sentence(text: str, a: int, b: int, pad: int = 160) -> str:
    s = max(0, a - pad)
    e = min(len(text), b + pad)
    seg = text[s:e]
    # 尽量切到句子边界
    left = max(seg.rfind(". ", 0, a - s), seg.rfind("\n", 0, a - s))
    right_candidates = [x for x in (seg.find(". ", b - s), seg.find("\n", b - s)) if x != -1]
    right = min(right_candidates) if right_candidates else len(seg)
    return one_line(seg[left + 1 if left >= 0 else 0: right + 1], 400)


def _valid(name: str) -> bool:
    parts = name.split()
    name_words = [p for p in parts if NAME_WORD.match(p)]
    if not name_words:
        return False
    if len(parts) == 1:
        return False
    if all(p.lower() in STOP_TOKENS for p in name_words):
        return False
    if len(name) > 45:
        return False
    return NAME_WORD.match(parts[-1]) is not None


def _surname(name: str) -> str:
    parts = [p for p in name.split() if NAME_WORD.match(p)]
    return parts[-1] if parts else name


def _email_matches(email: str, name: str) -> bool:
    local = norm_name(email.split("@")[0].replace(".", " ").replace("_", " ").replace("-", " "))
    sur = norm_name(_surname(name)).replace(" ", "")
    if not sur or len(sur) < 3:
        return False
    return sur in local.replace(" ", "")


def extract_people(text: str, org_name: str = "", links: list[dict] | None = None) -> list[dict]:
    text = text or ""
    if len(text) > 80000:
        text = text[:80000]
    extra_stop = {w.lower() for w in re.findall(r"[A-Za-zÀ-ÿ]+", org_name or "") if len(w) > 2}
    cands: dict[str, Cand] = {}

    def add(name: str, role: str, score: float, a: int, b: int, prefix: str = ""):
        name = name.strip()
        if not _valid(name):
            return
        key = norm_name(name)
        c = cands.get(key)
        if not c:
            c = cands[key] = Cand(name=name, prefix=prefix)
        c.mentions += 1
        if prefix and not c.prefix:
            c.prefix = prefix
        # HR 判断只看“本句中人名之前”和人名后紧邻的一小段，避免被同句其他人的 HR 字样误伤
        sent_start = max(text.rfind(". ", 0, a), text.rfind("\n", 0, a), a - 160, 0)
        ctx = text[sent_start: min(len(text), b + 25)]
        if HR_CONTEXT.search(ctx) and role != "pi":
            role, score = "hr", min(score, 0.3)
        # 科研内容咨询的联系人，大概率就是 PI
        if role == "contact" and re.search(r"(scientific|research|project|field of activity|content|"
                                           r"position itself|the project|scientific questions)",
                                           text[sent_start:b], re.I):
            score = max(score, 0.75)
        c.roles[role] = max(c.roles.get(role, 0), score)
        if len(c.evidence) < 3:
            c.evidence.append(_sentence(text, a, b))

    # 1) 导师线索
    for m in SUP_CUE.finditer(text):
        p = m.end()
        h = HONORIFIC.match(text, p)
        prefix = ""
        if h:
            prefix = h.group(0).strip()
            p = h.end()
        nm, e = _scan_name(text, p, extra_stop)
        if nm:
            cue = m.group(0).lower()
            role = "co_pi" if ("collaboration" in cue or "together" in cue) else "pi"
            add(nm, role, 0.85 if prefix else 0.7, m.start(), e, prefix)
    # 2) 联系线索
    for m in CONTACT_CUE.finditer(text):
        p = m.end()
        h = HONORIFIC.match(text, p)
        prefix = ""
        if h:
            prefix = h.group(0).strip()
            p = h.end()
        nm, e = _scan_name(text, p, extra_stop)
        if nm:
            add(nm, "contact", 0.65 if prefix else 0.5, m.start(), e, prefix)
    # 3) 称谓 + 人名
    for h in HONORIFIC.finditer(text):
        nm, e = _scan_name(text, h.end(), extra_stop)
        if nm:
            add(nm, "mentioned", 0.45, h.start(), e, h.group(0).strip())
        else:
            # 只有姓：Prof. Immerzeel
            m = _TOKEN.match(text, h.end())
            if m and NAME_WORD.match(m.group(1).rstrip(".")) and m.group(1).lower() not in STOP_TOKENS:
                sur = m.group(1).rstrip(".")
                key = "~" + norm_name(sur)
                c = cands.get(key) or Cand(name=sur, prefix=h.group(0).strip(), partial=True)
                c.mentions += 1
                c.roles["mentioned"] = max(c.roles.get("mentioned", 0), 0.35)
                if len(c.evidence) < 2:
                    c.evidence.append(_sentence(text, h.start(), m.end()))
                cands[key] = c
    # 4) X's group / lab
    for m in POSSESSIVE.finditer(text):
        # 向前最多 5 个词
        seg_start = max(0, m.start() - 60)
        seg = text[seg_start:m.start()]
        words = re.findall(rf"[{UP}][{LO}'’\-]+|[{UP}]\.|(?:van|von|der|den|de|di|da|du|le|ter|ten)\b", seg)
        name_words = []
        for w in reversed(words):
            if w.lower() in STOP_TOKENS:
                break
            name_words.insert(0, w)
            if len(name_words) >= 3:
                break
        nm = " ".join(name_words)
        if nm:
            add(nm, "pi", 0.8, m.start() - len(nm), m.end())

    # 5) 机构（人名）并列，如 “the AWI (Angelika Humbert), the University of Fribourg (Horst Machguth)”
    for m in re.finditer(r"\(\s*", text):
        before = text[max(0, m.start() - 70):m.start()]
        if not re.search(r"(Universit|Institut|Centre|Center|College|School|Lab|Survey|[A-Z]{2,6}\s*$)", before):
            continue
        nm, e = _scan_name(text, m.end(), extra_stop)
        if nm and text[e:e + 2].strip().startswith(")"):
            sent = _sentence(text, m.start(), e)
            sc = 0.6 if re.search(r"(collaboration|consortium|PIs|principal investigators|partners|team consists)",
                                  sent, re.I) else 0.4
            add(nm, "co_pi", sc, m.start(), e)

    # 合并“只有姓”的候选到完整人名
    full = {k: c for k, c in cands.items() if not k.startswith("~")}
    for k, c in list(cands.items()):
        if not k.startswith("~"):
            continue
        sur = k[1:]
        match = next((fc for fc in full.values() if norm_name(_surname(fc.name)) == sur), None)
        if match:
            match.mentions += c.mentions
            for r, s in c.roles.items():
                match.roles[r] = max(match.roles.get(r, 0), s)
            if c.prefix and not match.prefix:
                match.prefix = c.prefix
            del cands[k]

    # 邮箱关联
    emails = list(dict.fromkeys(e.strip(".") for e in _EMAIL.findall(text)))
    for c in cands.values():
        for e in emails:
            if _email_matches(e, c.name):
                c.emails.append(e)
        if c.partial and c.emails:
            # 用邮箱补全：w.w.immerzeel@uu.nl -> 保留 Prof. Immerzeel，加邮箱
            pass

    # 主页：链接文字等于人名
    homepages: dict[str, str] = {}
    for l in links or []:
        t = norm_name(l.get("text", ""))
        if t and t in cands and l.get("href", "").startswith("http"):
            homepages.setdefault(t, l["href"])

    out = []
    order = {"pi": 4, "co_pi": 3, "contact": 2, "mentioned": 1, "hr": 0}
    for key, c in cands.items():
        role = max(c.roles, key=lambda r: (order[r], c.roles[r]))
        conf = c.roles[role]
        if c.emails:
            conf += 0.1
        if c.mentions >= 2:
            conf += 0.05
        if c.partial:
            conf -= 0.15
        if role == "mentioned" and c.partial:
            continue
        out.append({
            "name": c.name, "prefix": c.prefix, "role": role, "confidence": round(min(conf, 0.99), 2),
            "evidence": c.evidence[:2], "email": c.emails[0] if c.emails else "",
            "homepage": homepages.get(key, ""), "partial": c.partial, "mentions": c.mentions,
        })
    out.sort(key=lambda x: (-order[x["role"]], -x["confidence"]))
    return out[:8]


def emails_in(text: str) -> list[str]:
    return list(dict.fromkeys(e.strip(".") for e in _EMAIL.findall(text or "")))


def ascii_key(name: str) -> str:
    return re.sub(r"[^a-z]", "", strip_accents(name).lower())
