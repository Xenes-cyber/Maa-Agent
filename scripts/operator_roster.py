"""Compatibility entry point for roster commands."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from maa_agent.roster import *

if __name__ == "__main__":
    main()
