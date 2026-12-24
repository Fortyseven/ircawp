#!/usr/bin/env python
"""Send one prompt or /command to ircawp from the command line, without Slack."""

import argparse
import sys

import yaml
from rich.console import Console

from app.agent import Agent
from app.core import PluginManager


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config.yml", help="config file path")
    parser.add_argument("prompt", nargs="+", help="the prompt or /command to send")
    args = parser.parse_args()
    prompt = " ".join(args.prompt)

    with open(args.config) as f:
        config = yaml.safe_load(f)

    # Logs go to stderr so stdout holds the answer
    console = Console(stderr=True)
    agent = Agent(console=console, config=config)

    if prompt.startswith("/"):
        plugins = PluginManager(console=console, agent=agent)
        plugins.load_plugins()
        response, media, _, _ = plugins.execute_plugin(prompt.split(" ")[0][1:], prompt, "CLI")
        images = [media] if media else []
    else:
        response, images = agent.respond(prompt, username="CLI")

    print(response)
    for image in images:
        print(f"[image: {image}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
