"""Entry point: ``python -m alpha4200c [--config path]``."""

from __future__ import annotations

import argparse
import logging

import uvicorn

from .api import create_app
from .config import load_config


def main() -> None:
    parser = argparse.ArgumentParser(description="Alpha 4200C sign controller")
    parser.add_argument("--config", help="path to config.yaml (default: $ALPHA_CONFIG or ./config.yaml)")
    args = parser.parse_args()

    cfg = load_config(args.config)
    logging.basicConfig(
        level=cfg.log_level.upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    app = create_app(cfg)
    uvicorn.run(app, host=cfg.web.host, port=cfg.web.port, log_level=cfg.log_level.lower())


if __name__ == "__main__":
    main()
