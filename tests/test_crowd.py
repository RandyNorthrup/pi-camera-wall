"""Everybody who comes to the door at once is let in."""
import socket
from contextlib import ExitStack

from camera_wall.server import Server


def test_a_crowd_that_comes_at_once_waits_at_the_door_instead_of_being_sent_away():
    with ExitStack() as after, Server(("127.0.0.1", 0), None) as server:        # nobody answers yet: the Pi is busy
        for _ in range(40):
            after.enter_context(socket.create_connection(server.server_address, timeout=1))
