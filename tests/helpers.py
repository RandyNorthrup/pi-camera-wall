"""Programs for the watchdog to look after. They have to be in a module that another process can import."""

import os
import time


def fine(pulse, line):
    pulse.value = time.monotonic()


def crashes_twice(pulse, line):
    pulse.value = time.monotonic()
    with open(os.environ["COUNT"], "a", encoding="ascii") as file:
        file.write("x")
    if os.path.getsize(os.environ["COUNT"]) < 3:
        os._exit(11)


def freezes_once(pulse, line):
    with open(os.environ["COUNT"], "a", encoding="ascii") as file:
        file.write("x")
    if os.path.getsize(os.environ["COUNT"]) < 2:
        time.sleep(60)


def never(pulse, line):
    os._exit(3)


def runs(pulse, line):
    while True:
        pulse.value = time.monotonic()
        time.sleep(0.05)


def takes_display(pulse, line):
    from camera_wall.app import take_display
    take_display(line)
    with open(os.environ["COUNT"], "w", encoding="ascii") as file:
        file.write("has it")
