"""What the app is doing, printed in its window: one line per action, step and result."""
import atexit
import logging
import logging.handlers
import queue
import sys
import threading

logger = logging.getLogger("reel")
logger.setLevel(logging.INFO)
logger.propagate = False
_here = threading.local()


def tag(text):
    """What this thread is working on. It goes in front of every line it logs, so work at the same time can be told apart."""
    _here.tag = text


def current():
    """This thread's tag, to hand on to a thread it starts."""
    return getattr(_here, "tag", "")


def say(text, who=None):
    who = who or getattr(_here, "tag", "")
    text = " ".join(str(text).split())
    logger.info("%s", (f"[{who}] " if who else "") + (text if len(text) <= 600 else text[:600] + "…"))


def start():
    """Print from a separate thread: clicking in a Windows console pauses its output, and that must never pause the work."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    out = logging.StreamHandler(sys.stdout)
    out.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
    q = queue.SimpleQueue()
    logger.addHandler(logging.handlers.QueueHandler(q))
    listener = logging.handlers.QueueListener(q, out)
    listener.start()
    atexit.register(listener.stop)
