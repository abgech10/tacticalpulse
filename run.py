"""Start the website:  python run.py   ->  http://127.0.0.1:5000   (TFA_HOST / TFA_PORT to change)

v6-C8: Recruitment is a separate service. Start it too (python -m recruitment, port 5001), with the same
TFA_INTERNAL_SECRET in both environments, or run both with  docker compose up --build  (README). Without it the
site works and the Recruitment page says it is temporarily unavailable."""
import logging
import signal
import sys

from backend import config
from backend.main import create_app

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))   # docker stop: exit at once (PID 1 ignores it otherwise)
    create_app().run(host=config.HOST, port=config.PORT, debug=False, threaded=True)
