"""Run the DigitalOcean pre-deploy migration."""

import argparse
from pathlib import Path

from alembic import command
from alembic.config import Config

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["migrate", "status"])
    config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
    if parser.parse_args().action == "migrate":
        command.upgrade(config, "head")
    else:
        command.current(config)
