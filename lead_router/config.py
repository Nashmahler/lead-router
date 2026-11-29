"""Load the ICP and routing rules from data/*.yaml."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _load(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_icp(path=None):
    return _load(path or DATA / "icp.yaml")


def load_routing(path=None):
    return _load(path or DATA / "routing.yaml")
