"""Console worker for already enabled local jobs. Exits on Ctrl+C. No installation."""
import sys
from pathlib import Path
from threading import Event
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'outputs'))
import report_clock

if __name__=='__main__':
    report_clock.cycle()
    if '--once' not in sys.argv:
        try:report_clock.loop(Event())
        except KeyboardInterrupt:pass
