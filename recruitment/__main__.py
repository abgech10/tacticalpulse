"""Start the recruitment service:  python -m recruitment   ->  http://127.0.0.1:5001  (TFA_HOST / TFA_PORT to change)"""
import logging
import signal
import sys

from recruitment import config
from recruitment.app import create_app

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))   # docker stop: exit at once (PID 1 ignores it otherwise)
    create_app().run(host=config.HOST, port=config.PORT, debug=False, threaded=True)
