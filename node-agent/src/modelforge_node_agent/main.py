import argparse
import asyncio
import logging
import signal

from modelforge_node_agent.agent import NodeAgent
from modelforge_node_agent.preflight import AgentStartupError
from modelforge_node_agent.settings import AgentSettings


async def run_agent(*, preflight_only: bool = False) -> None:
    agent = NodeAgent(AgentSettings())
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, agent.stop)
    try:
        if preflight_only:
            agent.preflight()
            logging.getLogger(__name__).info("Node Agent accelerator preflight passed")
            return
        await agent.run()
    finally:
        agent.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="ITWorx ModelForge Node Agent")
    parser.add_argument(
        "--preflight",
        action="store_true",
        help="validate the accelerator runtime without enrollment or publication",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    # One INFO line per heartbeat, telemetry and poll request is noise; failures are logged by
    # the agent itself with the status, method and path.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(run_agent(preflight_only=args.preflight))
    except AgentStartupError as exc:
        logging.getLogger(__name__).critical("%s", exc.problem)
        raise SystemExit(3) from None


if __name__ == "__main__":
    main()
