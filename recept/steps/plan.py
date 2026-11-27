"""Step 3: three posts, each with a goal, format, concept and reason."""

from recept.claude import ask as ask_claude
from recept.claude import data_block
from recept.config import Config
from recept.models import Analysis, Brief, Plan
from recept.project import Project
from recept.steps.common import facts_block, instructions, json_block, media_line, require, save_run


def plan_rules(usable: set[str]):
    def check(plan: Plan) -> None:
        for post in plan.posts:
            unknown = [f for f in post.fact_ids if f not in usable]
            if unknown:
                raise ValueError(f"Objava {post.id} koristi činjenice koje ne postoje ili nisu potvrđene: "
                                 f"{', '.join(unknown)}. Koristi samo ID-ove s popisa.")
        goals = [post.goal.strip().lower() for post in plan.posts]
        if len(set(goals)) < 3:
            raise ValueError("Sve tri objave moraju imati različit cilj.")

    return check


def run_plan(project: Project, ask=ask_claude, config: Config | None = None) -> Plan:
    require(project, "plan")
    config = config or Config()
    brief = project.load_current("brief", Brief)
    analysis = project.load_current("analysis", Analysis)
    usable = [fact for fact in project.facts() if fact.usable]
    ideas = "\n".join(f"Ideja {n}: {idea}" for n, idea in enumerate(brief.ideas, start=1)) or "(nema ideja)"
    prompt = "\n\n".join([
        instructions("plan"),
        json_block("brief", brief),
        data_block("ideje", ideas),
        json_block("analiza", analysis),
        facts_block(usable),
        data_block("materijali", "\n".join(media_line(i) for i in project.media() if i.kind != "font") or "(nema)"),
    ])
    upstream = project.upstream_hash("plan")
    result = ask(prompt, [], Plan, step="plan", project=project, config=config,
                 check=plan_rules({fact.id for fact in usable}))
    posts = [post.model_copy(update={"idea_source": "user" if index < len(brief.ideas) else "ai"})
             for index, post in enumerate(result.posts)]
    result = Plan(posts=posts)
    save_run(project, "plan", result, upstream)
    return result
