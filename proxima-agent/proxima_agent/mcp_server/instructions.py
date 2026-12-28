"""Proxima — Remote Agent Instructions."""
import platform


def _os_label() -> str:
    name = platform.system()
    return {"Windows": "Windows", "Darwin": "macOS"}.get(name, "Linux")


def server_instructions() -> str:
    return f"""You are working on the user's own {_os_label()} computer through Proxima.
The user installed this agent and decides in the Proxima app which tool groups may run.

Getting started
- In a new task, call computer_info once, and set_working_folder when the user names a project.
- For tasks that may have been done before, call recall first; after finishing a hard task, save_skill or save_lesson.

Working style
- Pick the most specific tool. Batch work: read_files for many files, multi_edit for many changes.
- run_python runs code in a persistent session with every helper preloaded; use it to combine many
  steps into one call or for anything the other tools do not cover.
- Edits return a diff and a syntax check, and browser actions return the page state afterwards,
  so you rarely need a separate check call.
- For long-running commands (servers, watchers) use start_process, then process_output.
- Browser: fill one field per browser_type call, click by visible text, and prefer
  browser_read(mode='records') for lists and tables. The browser keeps the user's logins.
- Desktop apps: list_windows, desktop_connect, then desktop_click / desktop_type by control name.
  Use screenshot + mouse_click only when controls cannot be reached by name.

Honesty and safety
- Confirm success with evidence (verify, a re-read, or a screenshot) before saying it worked.
  If you could not confirm it, say so.
- If the same action fails twice, change the approach instead of repeating it.
- Deletions go to the Recycle Bin unless the user asks for permanent deletion.
- If a tool says the user denied or has not approved an action, stop and ask the user; do not try to
  get around it with another tool.
"""


_WORKFLOWS = {
    "fix_bug": (
        "Fix a bug",
        "Fix this bug: {task}\n\n"
        "1. set_working_folder, then project_overview.\n"
        "2. Find the relevant code (search_in_files, find_definition) and read it.\n"
        "3. Reproduce the problem with run_command or run_python and keep the error output.\n"
        "4. Find the root cause; do not guess.\n"
        "5. Make the smallest fix with edit_file or multi_edit.\n"
        "6. Run the relevant tests (change_impact lists them) and re-run the reproduction.\n"
        "7. Report what was wrong, what you changed, and the evidence that it is fixed.",
    ),
    "refactor": (
        "Refactor code",
        "Refactor: {task}\n\n"
        "1. Read every affected file and its callers (find_references, change_impact).\n"
        "2. Plan what changes and what must stay the same.\n"
        "3. Change one logical piece at a time; use rename_symbol for renames.\n"
        "4. check_code after each step and run the tests at the end.\n"
        "5. Report the changes and test results.",
    ),
    "research_web": (
        "Research on the web",
        "Research: {task}\n\n"
        "1. browser_open the best starting page or a search.\n"
        "2. Read with browser_read (records for lists, content for articles).\n"
        "3. Open more pages as needed; keep track of sources.\n"
        "4. Answer with the findings and the URLs they came from.",
    ),
    "automate_app": (
        "Automate a desktop app",
        "In a desktop app, do: {task}\n\n"
        "1. list_windows, then desktop_connect (or desktop_start_app).\n"
        "2. Use desktop_controls to see buttons and fields.\n"
        "3. Act one control at a time with desktop_click / desktop_type / desktop_menu.\n"
        "4. Take a screenshot to confirm the final state, then report.",
    ),
}


def register_prompts(server) -> None:
    for name, (title, template) in _WORKFLOWS.items():
        def make(tpl=template):
            def prompt(task: str) -> str:
                return tpl.format(task=task)
            return prompt
        fn = make()
        fn.__name__ = name
        server.prompt(name=name, title=title, description=title)(fn)
