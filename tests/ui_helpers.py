import time


def wait_for(root,condition,timeout=5):
    """Let Tk and the presentation worker exchange real asynchronous results."""
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        root.update()
        if condition():
            return
        time.sleep(.01)
    raise AssertionError('Timed out waiting for Tk presentation')
