"""Run roster commands from a source checkout."""
from pathlib import Path
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from maa_agent.accounts.roster import main

    main()
