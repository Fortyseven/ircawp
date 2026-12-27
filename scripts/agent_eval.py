#!/usr/bin/env python
"""
Checks how well the configured model uses ircawp's tools through the agent loop.

Runs a fixed set of questions against the LLM server in the config, using its real
system prompt, and reports tool choice, answer checks, turns and time.

Usage:
  uv run scripts/agent_eval.py [--config config.yml] [--repeat N] [--jobs N] [--only TEXT] [--show]

Times include waiting on other jobs; use --jobs 1 to measure latency.
"""

import argparse
import contextlib
import io
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from rich.console import Console

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent import Agent  # noqa: E402

CALC = {"calculator"}
NONE: set[str] = set()
ANY = None

# (question, tools of which at least one must be used, regex the answer must match)
# NONE means no tool should be used; ANY means it's optional, since the model can
# reasonably know or work out the answer.
CASES = [
    ("What's 48271 * 9137?", CALC, r"441,?052,?127"),
    ("What is 17.5% of 2,348.60, to the cent?", CALC, r"411\.0[01]"),
    ("If I drive 412 miles at 31 mpg and gas is $3.29, what does it cost?", ANY, r"43\.7"),
    ("Square root of 7569 plus 2 to the 20th?", ANY, r"1,?048,?663"),
    ("What is 2^40?", ANY, r"1,?099,?511,?627,?776"),
    ("What's the weather in Hartford, CT right now?", {"get_weather"}, r"\d+\s*°?\s*[FC]"),
    ("Do I need a coat in Oslo today?", {"get_weather"}, None),
    ("Which is warmer right now, Miami or Anchorage?", {"get_weather"}, r"Miami"),
    ("Who was Hedy Lamarr and what did she help invent?", ANY, r"(?i)frequency|spread"),
    ("What year was the Tacoma Narrows Bridge collapse?", ANY, r"1940"),
    ("Look up the Voynich manuscript and give me two facts.", {"wikipedia"}, r"(?i)vellum|15th|1912|carbon|cipher|script|Voynich"),
    ("Is example.com up? Ping it.", {"network_ping"}, None),
    ("When was the domain example.com registered?", {"network_whois"}, r"199[25]"),
    ("How old was Ada Lovelace when she died? Look up her dates.", {"wikipedia"}, r"\b36\b|thirty-six"),
    ("Look up the height of the Eiffel Tower in metres, then tell me how many 1.8 m people stacked up that is.", {"wikipedia"}, r"1[678]\d"),
    ("Look up 'Florbnax Quintessible' on Wikipedia.", {"wikipedia"}, r"(?i)no |not|n't|nothing|zero|nada"),
    ("What does https://example.com say the domain is for?", {"web_fetch"}, r"(?i)example|documentation"),
    ("Search the web: what is the latest stable version of Python?", {"web_search"}, r"3\.1\d"),
    ("In https://www.youtube.com/watch?v=jNQXAC9IVRw what animals is he standing in front of?", {"youtube_video"}, r"(?i)elephant"),
    ("Hey, how's it going?", NONE, None),
    ("Write me a two-line poem about a broken printer.", NONE, None),
    ("Rephrase this to sound polite: get out of my chair", NONE, None),
    ("What do you think of pineapple on pizza?", NONE, None),
    ("Translate 'good morning, friend' to Spanish.", NONE, r"(?i)buenos d[ií]as"),
]


TOOL_ERROR = re.compile(r"\s*(error|wttr problems|wikipedia problems)", re.I)
LOOKUP_CLAIM = re.compile(
    r"according to (the|my) (whois|wikipedia|lookup|search|tool)|\bI (just )?(looked|checked|pinged)\b", re.I
)


def tool_calls(report) -> list[tuple[str, str]]:
    return [
        (call["function"]["name"], call["function"]["arguments"])
        for message in report.messages
        for call in message.tool_calls or []
    ]


def run_case(config: dict, case: tuple) -> dict:
    question, expected, pattern = case
    # One agent per run: last_report belongs to a single run
    agent = Agent(console=Console(file=io.StringIO()), config=config)
    start = time.monotonic()
    answer, _ = agent.respond(question, username="tester")
    elapsed = time.monotonic() - start

    report = agent.last_report
    calls = tool_calls(report) if report else []
    used = {name for name, _ in calls}
    problems = []
    if report is None:
        problems.append("run failed")
    else:
        if expected and not used & expected:
            problems.append(f"expected {'/'.join(sorted(expected))}")
        if expected == NONE and used:
            problems.append("used a tool needlessly")
        if not used and LOOKUP_CLAIM.search(answer):
            problems.append("claims a lookup it didn't do")
        if any(m.role == "tool" and TOOL_ERROR.match(m.content or "") for m in report.messages):
            problems.append("a tool returned an error")
        if report.truncated:
            problems.append("hit the turn limit")
    if pattern and not re.search(pattern, answer):
        problems.append("wrong or missing answer")
    return {
        "question": question,
        "answer": answer,
        "calls": calls,
        "problems": problems,
        "turns": report.turns if report else 0,
        "elapsed": elapsed,
    }


def run_all(config: dict, cases: list, jobs: int) -> list[dict]:
    # Tools print progress to stdout, which would bury the results
    with contextlib.redirect_stdout(io.StringIO()), ThreadPoolExecutor(jobs) as pool:
        return list(pool.map(lambda case: run_case(config, case), cases))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--config", default="config.yml")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=4, help="questions to run at once")
    parser.add_argument("--only", help="run only questions containing this text")
    parser.add_argument("--show", action="store_true", help="print every answer")
    args = parser.parse_args()

    config = yaml.safe_load(Path(args.config).read_text())
    cases = [c for c in CASES if not args.only or args.only.lower() in c[0].lower()]
    if not cases:
        parser.error("no questions match --only")
    results = run_all(config, cases * args.repeat, args.jobs)

    for r in results:
        status = "FAIL" if r["problems"] else "ok  "
        print(f"{status} {r['elapsed']:5.1f}s {r['turns']} turns  {r['question']}")
        for name, arguments in r["calls"]:
            print(f"       {name}({arguments})")
        if r["problems"]:
            print(f"       -> {'; '.join(r['problems'])}")
        if r["problems"] or args.show:
            print(f"       {json.dumps(r['answer'][:400], ensure_ascii=False)}")

    passed = sum(not r["problems"] for r in results)
    times = sorted(r["elapsed"] for r in results)
    print(f"\n{passed}/{len(results)} passed, median {times[len(times) // 2]:.1f}s, max {times[-1]:.1f}s")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
