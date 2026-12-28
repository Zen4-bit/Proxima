"""Memory tools: facts, skills and lessons stored on this computer."""
import threading
from typing import Annotated, Optional

from pydantic import Field

from ...recall import lessons
from ...recall.insights import InsightStore
from ...recall.skills import SkillRetriever, SkillStore
from ...recall.strategies import strategies
from ._common import fail, short

_insights = InsightStore()
_skills = SkillStore()
_skills_lock = threading.Lock()


def _format_skill(s) -> str:
    rate = f"{s.success_rate:.0%}" if s.uses else "new"
    lines = [f"• {s.name} [{s.status}, {rate}, used {s.uses}x] — when: {', '.join(s.triggers) or '-'}"]
    lines += [f"    do: {g}" for g in s.guidance[:6]]
    lines += [f"    avoid: {g}" for g in s.negative_guidance[:3]]
    lines += [f"    check: {g}" for g in s.verification[:3]]
    return "\n".join(lines)


def register(kit) -> None:
    @kit.tool("memory", title="Remember", summary=lambda p: f"Remember {p['key']}")
    def remember(
        key: Annotated[str, Field(description="Short name, e.g. 'preferred_language' or 'project_x_db'.")],
        value: str,
        category: Annotated[str, Field(description="user_pref, workspace, pattern, or any short label.")] = "user_pref",
    ) -> str:
        """Save a lasting fact about the user or their setup (preferences, project
        details, accounts they use) so future chats can use it. Update by saving the
        same key again."""
        if not _insights.save(category, key, value):
            fail("Could not save that memory.")
        return "Saved."

    @kit.tool("memory", title="Recall", read_only=True, summary=lambda p: f"Recall {short(p.get('query') or 'everything', 50)}")
    def recall(
        query: Annotated[str, Field(description="What you are about to do, e.g. 'deploy the blog'.")] = "",
        context: Annotated[Optional[str], Field(description="Site or app for past lessons, e.g. 'github.com' or 'Excel'.")] = None,
    ) -> str:
        """Look up saved facts, skills and past lessons relevant to a task. Call this
        at the start of a task that might have been done before."""
        parts = []
        facts = _insights.get_relevant(query, limit=12)
        if facts:
            parts.append(facts)
        with _skills_lock:
            found = SkillRetriever(_skills).semantic_search(query, top_k=5) if query else []
        if found:
            parts.append("Skills:\n" + "\n".join(_format_skill(s) for s in found))
        past = lessons.recall(context or query, limit=5) if (context or query) else []
        if past:
            parts.append(lessons.format_for_prompt(past))
        older = strategies.find(query, top_k=3) if query else []
        if older:
            parts.append("Earlier strategies:\n" + "\n".join(
                f"• {s.get('trigger')}: {s.get('strategy')} ({s.get('success_rate', 0):.0%})" for s in older))
        return "\n\n".join(parts) or "Nothing saved yet for this."

    @kit.tool("memory", title="All memories", read_only=True, summary=lambda p: "List memories")
    def list_memories() -> list:
        """Every saved fact."""
        return _insights.list_all()

    @kit.tool("memory", title="Forget", summary=lambda p: f"Forget {p['key']}")
    def forget(key: str, category: Optional[str] = None) -> str:
        """Delete a saved fact by its key."""
        n = _insights.forget(key, category)
        if not n:
            fail(f"No memory named '{key}'.")
        return f"Forgot {n} item(s)."

    @kit.tool("memory", title="Save skill", summary=lambda p: f"Save skill {p['name']}")
    def save_skill(
        name: Annotated[str, Field(description="snake_case name, e.g. 'publish_npm_package'.")],
        when_to_use: Annotated[list[str], Field(description="Phrases describing tasks this fits.")],
        steps: Annotated[list[str], Field(description="What to do, in order.")],
        avoid: Annotated[Optional[list[str]], Field(description="Mistakes to avoid.")] = None,
        how_to_check: Annotated[Optional[list[str]], Field(description="How to confirm it worked.")] = None,
        tools: Annotated[Optional[list[str]], Field(description="Tool categories used, e.g. ['browser', 'terminal'].")] = None,
    ) -> str:
        """Save a reusable procedure after finishing a task that took real effort, so
        it can be done faster next time. Saving an existing name merges the new
        steps into it."""
        with _skills_lock:
            skill = _skills.save_candidate({
                "name": name.strip().replace(" ", "_").lower(),
                "trigger": when_to_use, "guidance": steps,
                "negative_guidance": avoid or [], "verification": how_to_check or [],
                "capabilities": tools or [],
            })
        return f"Saved skill '{skill.name}' (version {skill.version})."

    @kit.tool("memory", title="Report skill result", summary=lambda p: f"Skill {p['name']}: {'worked' if p['worked'] else 'failed'}")
    def skill_result(name: str, worked: bool) -> str:
        """Tell the agent whether a recalled skill worked. Skills that keep working
        become trusted; ones that fail are retired."""
        with _skills_lock:
            if not _skills.get(name):
                fail(f"No skill named '{name}'.")
            _skills.record_use(name, worked)
            s = _skills.get(name)
        return f"Recorded. '{name}' is now {s.status} ({s.success_rate:.0%} over {s.uses} uses)."

    @kit.tool("memory", title="Save lesson", summary=lambda p: f"Lesson for {p['context']}")
    def save_lesson(
        context: Annotated[str, Field(description="Site, app or project it applies to, e.g. 'github.com'.")],
        goal: str,
        what_worked: str,
        what_failed: str = "",
    ) -> str:
        """Note what finally worked (and what did not) for a specific site or app,
        such as a selector, menu path or command."""
        if not lessons.record_lesson(context, goal, what_worked, what_failed):
            fail("Could not save the lesson.")
        return "Lesson saved."
