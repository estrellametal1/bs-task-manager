"""Compatibility import for scripts using the former tools path."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portable_backend.gpu_workloads import *  # noqa: F403
