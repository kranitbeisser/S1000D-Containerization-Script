"""Stable command-line entrypoint; retain the historical script for compatibility."""
from pathlib import Path
import runpy


if __name__ == '__main__':
    runpy.run_path(str(Path(__file__).with_name('S1000DContainerizationScript_v2-2-6.py')),
                   run_name='__main__')
