"""Help articles and Ask ResilienceAI.

The articles live as Markdown files in app/help/ (front matter + body). They are the single source for the in-app
Help page, Ask ResilienceAI and the training guide, so the three never disagree.

Ask ResilienceAI answers how-to questions from those articles only:
- the articles are ranked against the question (BM25 over title, keywords, summary and body, with a small lift for
  articles about the page the person is on and for their roles);
- with AI_PROVIDER=rules (the default) the answer is the best-matching passage of the top article, word for word;
- with AI_PROVIDER=anthropic the model writes the answer from the top articles only. People's names in the question
  are replaced before sending. The answer must cite only the articles it was given and stay short; otherwise, or on
  any error, the rules answer is used and the reason is kept with the question.
It never reads test data. Questions are logged (not on a read-only site) so administrators can see what the help
doesn't answer yet.
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from sqlalchemy import and_, desc, insert, select, update

from .. import site
from ..config import settings
from ..db import t
from ..domain.enums import Role
from ..errors import Forbidden, NotFound, Unprocessable
from ..security import Ctx
from .common import now

HELP_DIR = Path(__file__).resolve().parent.parent / "help"
SECTIONS = ["Getting started", "Setting up", "Planning a test", "Running a test", "Closing a test",
            "Governance and oversight", "When things go wrong", "Reference"]
ROLE_NAMES = {
    "EnterpriseProgrammeAdministrator": "Programme administrator", "DRProgrammeManager": "DR programme manager",
    "TestManager": "Test manager", "TeamLead": "Team lead", "TechnicalStakeholder": "Technical stakeholder",
    "BusinessOwner": "Business owner", "RiskCompliance": "Risk and compliance", "SeniorManagement": "Senior management",
    "ExternalVendor": "External vendor", "Auditor": "Auditor", "ModelRiskCommittee": "Model-risk committee", "CISO": "CISO"}
INSIGHT_ROLES = (Role.ADMIN, Role.PROGRAMME_MANAGER)
PROMPT_VERSION = "help-v1"
MIN_SCORE = 6.0                  # below this the question isn't about anything the help covers
MIN_COVERAGE = 0.7               # share of the question's words the help must know ("who does the CEO report to": 1 of 3)
STOP = set("""a an and are as at be by can do does for from get go has have how i if in is it its me my of on or our
should so that the their them then there this to up use was we what when where which who why will with you your
please want need tell show give any about into would could whats im dont cant isnt doesnt
sent send got get make made said say thing someth anyth everyth just also still already now today""".split())


def _stem(w: str) -> str:
    w = re.sub(r"iz(e|ed|es|ing|ation|ations)$", r"is\1", w)      # organization = organisation, authorize = authorise
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9][a-z0-9\-]*", re.sub(r"['’]s?\b", "", (text or "").lower()))
    return [_stem(w) for w in words if w not in STOP and _stem(w) not in STOP and len(w) > 1]


def _parse(path: Path) -> dict:
    raw = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.*)", raw, re.S)
    if not m:
        raise ValueError(f"{path.name}: missing front matter")
    meta = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        meta[k.strip()] = v.strip()
    roles = [r.strip() for r in meta.get("roles", "all").split(",") if r.strip() and r.strip() != "all"]
    body = m.group(2).strip()
    return {"id": path.stem, "title": meta["title"], "section": meta["section"], "order": int(meta.get("order", 99)),
            "roles": roles, "page": meta.get("page") or None, "summary": meta.get("summary", ""),
            "keywords": [k.strip() for k in meta.get("keywords", "").split(",") if k.strip()], "body": body,
            "links": sorted(set(re.findall(r"\]\(/help/([a-z0-9\-]+)\)", body)))}


@lru_cache(maxsize=1)
def library() -> dict:
    arts = sorted((_parse(p) for p in HELP_DIR.glob("*.md")),
                  key=lambda a: (SECTIONS.index(a["section"]) if a["section"] in SECTIONS else 99, a["order"], a["title"]))
    fields = {}
    for a in arts:
        fields[a["id"]] = {"title": tokens(a["title"]), "keywords": tokens(" ".join(a["keywords"])),
                           "summary": tokens(a["summary"]), "body": tokens(a["body"])}
    n = len(arts)
    df: dict[str, int] = {}
    for f in fields.values():
        for w in set(f["title"] + f["keywords"] + f["summary"] + f["body"]):
            df[w] = df.get(w, 0) + 1
    idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
    avg = sum(len(f["body"]) for f in fields.values()) / max(n, 1)
    return {"articles": arts, "by_id": {a["id"]: a for a in arts}, "fields": fields, "idf": idf, "avg_body": avg}


def _for(a: dict, roles: set[str]) -> bool:
    return not a["roles"] or bool(roles & set(a["roles"]))


def _roles(ctx: Ctx) -> set[str]:
    return {str(r) for r in (ctx.me.roles or [])}


def articles(ctx: Ctx) -> dict:
    lib, roles = library(), _roles(ctx)
    out = [{k: a[k] for k in ("id", "title", "section", "summary", "page", "roles")} | {"for_you": _for(a, roles)}
           for a in lib["articles"]]
    return {"sections": SECTIONS, "articles": out}


def article(ctx: Ctx, article_id: str) -> dict:
    lib = library()
    a = lib["by_id"].get(article_id)
    if not a:
        raise NotFound("No help article with that name")
    related = [{"id": x, "title": lib["by_id"][x]["title"]} for x in a["links"] if x in lib["by_id"]]
    same = [{"id": x["id"], "title": x["title"]} for x in lib["articles"] if x["section"] == a["section"] and x["id"] != a["id"]]
    return {k: a[k] for k in ("id", "title", "section", "summary", "page", "roles", "body")} | {
        "role_names": [ROLE_NAMES.get(r, r) for r in a["roles"]], "for_you": _for(a, _roles(ctx)),
        "related": related, "in_this_section": same}


def search(question: str, page: str | None = None, roles: set[str] | None = None, limit: int = 3) -> list[tuple[float, dict]]:
    lib, q = library(), tokens(question)
    if not q:
        return []
    weights = {"title": 3.0, "keywords": 2.5, "summary": 1.5, "body": 1.0}
    scored = []
    for a in lib["articles"]:
        f, s = lib["fields"][a["id"]], 0.0
        for w in set(q):
            idf = lib["idf"].get(w)
            if not idf:
                continue
            for name, wt in weights.items():
                tf = f[name].count(w)
                if tf:
                    norm = 1.0 if name != "body" else (1 - 0.75 + 0.75 * len(f["body"]) / lib["avg_body"])
                    s += wt * idf * tf * 2.2 / (tf + 1.2 * norm)
        # phrases matter: "readiness exception" should beat two articles that each say one of the words
        ql = " ".join(re.findall(r"[a-z0-9\-]+", question.lower()))
        for kw in a["keywords"]:
            if " " in kw and kw in ql:
                s += 4.0
        if s and page and a["page"] and (page == a["page"] or (a["page"] != "/" and page.startswith(a["page"]))):
            s *= 1.15
        if s and roles and a["roles"] and roles & set(a["roles"]):
            s *= 1.1
        if s:
            scored.append((s, a))
    scored.sort(key=lambda x: -x[0])
    return scored[:limit]


def coverage(question: str, names: list[str] | None = None) -> float:
    """How much of the question is in the help's vocabulary. Off-topic questions often share one word with an
    article ("report") while the words that carry the meaning ("CEO") appear nowhere in the help.
    People's names are left out: "Rahul Das sent it" says nothing about what the question is."""
    words = set(tokens(question)) - set(tokens(" ".join(names or [])))
    return sum(1 for w in words if w in library()["idf"]) / len(words) if words else 0.0


def _passage(a: dict, question: str) -> str:
    """The part of the article (a heading's section, or the opening) that best matches the question."""
    parts, cur = [], {"heading": None, "lines": []}
    for line in a["body"].splitlines():
        if line.startswith("## "):
            parts.append(cur)
            cur = {"heading": line[3:].strip(), "lines": []}
        else:
            cur["lines"].append(line)
    parts.append(cur)
    q = set(tokens(question))
    best = max((p for p in parts if "".join(p["lines"]).strip()),
               key=lambda p: (len(q & set(tokens((p["heading"] or "") + " " + " ".join(p["lines"])))), p["heading"] is None))
    text = "\n".join(best["lines"]).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return (f"### {best['heading']}\n\n" if best["heading"] else "") + text


def _who(a: dict, roles: set[str]) -> str | None:
    if not a["roles"] or roles & set(a["roles"]):
        return None
    return "This is usually done by: " + ", ".join(ROLE_NAMES.get(r, r) for r in a["roles"]) + "."


def _rules_answer(question: str, hits: list[tuple[float, dict]], roles: set[str]) -> str:
    a = hits[0][1]
    out = f"From **{a['title']}**:\n\n{_passage(a, question)}"
    who = _who(a, roles)
    return out + (f"\n\n> {who}" if who else "")


SYSTEM = (
    "You are Ask ResilienceAI, the help assistant inside ResilienceAI, a bank's resilience-test coordination tool. "
    "Answer the person's how-to question using ONLY the help articles provided. Rules: be brief and practical, "
    "use numbered steps for procedures and the exact button and tab names from the articles in **bold**; do not "
    "invent features, buttons, numbers or policies; if the articles don't answer the question, say so in one "
    "sentence and suggest the closest article; you cannot see any test data, so for questions about a specific "
    "test's status tell them where in the tool to look; take the person's roles into account and say when "
    "someone else must do a step. Markdown only for bold, numbered and bulleted lists. End with a line "
    "'Sources: [id], [id]' listing the ids of the articles you used. Keep under 220 words."
)


def _model_answer(question: str, hits: list[tuple[float, dict]], roles: set[str], names: list[str], transport=None):
    """(answer, model, fallback_reason). answer is None when the rules answer must be used."""
    import httpx

    from ..ai.provider import MAX_TOKENS, api_error, pseudonymise, reply_text
    safe_q, mapping = pseudonymise(question, names)
    docs = "\n\n".join(f"<article id=\"{a['id']}\" title=\"{a['title']}\" for=\"{', '.join(ROLE_NAMES.get(r, r) for r in a['roles']) or 'everyone'}\">\n"
                       f"{a['body']}\n</article>" for _, a in hits)
    who = ", ".join(ROLE_NAMES.get(r, r) for r in sorted(roles)) or "no roles"
    try:
        with httpx.Client(timeout=settings.ai_timeout_s, transport=transport) as c:
            r = c.post("https://api.anthropic.com/v1/messages", headers={
                "x-api-key": settings.anthropic_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                content=json.dumps({"model": settings.ai_model, "max_tokens": MAX_TOKENS, "system": SYSTEM,
                                    "messages": [{"role": "user", "content": f"Help articles:\n\n{docs}\n\nThe person's roles: {who}"
                                                                             f"\n\nQuestion: {safe_q}"}]}))
        if r.status_code != 200:
            return None, settings.ai_model, api_error(r)
        out, why = reply_text(r)
        if why:
            return None, settings.ai_model, why
    except Exception as e:  # noqa: BLE001 - any failure falls back to the article text
        return None, settings.ai_model, f"model call failed ({type(e).__name__})"
    given = {a["id"] for _, a in hits}
    cited = set(re.findall(r"\[([a-z0-9\-]+)\]", out.split("Sources:")[-1])) if "Sources:" in out else set()
    if not out:
        return None, settings.ai_model, "model returned no text"
    if len(out) > 2500:
        return None, settings.ai_model, "model answer was too long"
    if cited - given:
        return None, settings.ai_model, f"model cited articles it wasn't given: {', '.join(sorted(cited - given))}"
    if re.search(r"https?://", out):
        return None, settings.ai_model, "model included a web address"
    for token, name in mapping.items():
        out = out.replace(token, name)
    out = re.sub(r"\n*Sources:.*$", "", out, flags=re.S).strip()
    return out, settings.ai_model, None


def ask(ctx: Ctx, question: str, page: str | None = None, transport=None) -> dict:
    if ctx.me.is_agent or ctx.me.is_automation:
        raise Forbidden("Ask ResilienceAI is for people")
    q = (question or "").strip()
    if len(q) < 3:
        raise Unprocessable("Type a question, for example: How do I import my checklist?")
    if len(q) > 500:
        raise Unprocessable("Keep the question under 500 characters")
    roles = _roles(ctx)
    u = t("users")
    names = [r.display_name for r in ctx.conn.execute(select(u.c.display_name))]
    hits = [h for h in search(q, page, roles) if h[0] >= MIN_SCORE] if coverage(q, names) >= MIN_COVERAGE else []
    hits = [h for h in hits if h[0] >= 0.5 * hits[0][0]] if hits else []        # weak runners-up only add noise
    provider, model, why = "rules", None, None
    if not hits:
        near = [{"id": a["id"], "title": a["title"]} for a in library()["articles"]
                if page and a["page"] and page.startswith(a["page"]) and _for(a, roles)][:3]
        answer = ("I couldn't find that in the help articles. Try other words, or open **Help** to browse every article."
                  + (" These are about the page you're on:" if near else ""))
        sources = near
    else:
        answer = None
        if settings.ai_provider == "anthropic" and settings.anthropic_api_key:
            answer, model, why = _model_answer(q, hits, roles, names, transport)
            if answer:
                provider = "anthropic"
        if not answer:
            answer = _rules_answer(q, hits, roles)
        sources = [{"id": a["id"], "title": a["title"]} for _, a in hits]
    from ..ai.provider import CODE
    if provider == "rules" and CODE.search(q):
        answer = ("I can't see test data, so open the test from **Tests** to check its status. "
                  "Here is what the help says:\n\n" + answer)
    record_id = None
    if not site.read_only():
        hq = t("help_questions")
        record_id = ctx.conn.execute(insert(hq).values(
            tenant_id=ctx.me.tenant_id, user_id=ctx.me.user_id, question=q, page=(page or "")[:200] or None,
            article_ids=[s["id"] for s in sources] if hits else [], answered=bool(hits), provider=provider, model=model,
            prompt_version=PROMPT_VERSION, fallback_reason=why).returning(hq.c.id)).scalar()
    return {"id": record_id, "question": q, "answer": answer, "answered": bool(hits), "sources": sources,
            "provider": provider, "note": ("Written by AI from the articles listed. Check the article for full steps."
                                           if provider == "anthropic" else "Taken from the help articles.")}


def feedback(ctx: Ctx, question_id: UUID, helpful: bool) -> dict:
    hq = t("help_questions")
    row = ctx.conn.execute(update(hq).where(and_(hq.c.id == question_id, hq.c.user_id == ctx.me.user_id))
                           .values(helpful=helpful, feedback_at=now()).returning(hq.c.id)).first()
    if not row:
        raise NotFound("Question not found")
    return {"id": question_id, "helpful": helpful}


def insights(ctx: Ctx, limit: int = 50) -> dict:
    """Questions the help didn't answer, or answered unhelpfully: what to write next."""
    if not ctx.me.has(*INSIGHT_ROLES):
        raise Forbidden("Only administrators and programme managers can see questions asked")
    hq = t("help_questions")
    rows = ctx.conn.execute(select(hq.c.id, hq.c.question, hq.c.page, hq.c.answered, hq.c.helpful, hq.c.created_at)
                            .where(~hq.c.answered | (hq.c.helpful.is_(False)))
                            .order_by(desc(hq.c.created_at)).limit(limit)).mappings().all()
    total = ctx.conn.execute(select(hq.c.answered, hq.c.helpful)).all()
    return {"needs_attention": [dict(r) for r in rows],
            "totals": {"asked": len(total), "unanswered": sum(1 for a, _ in total if not a),
                       "helpful": sum(1 for _, h in total if h is True), "not_helpful": sum(1 for _, h in total if h is False)}}
