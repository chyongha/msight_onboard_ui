"""
Console output that threads can't glue together.

print() writes the text and the line break as two separate writes, so when the
UDP listener threads, the collision worker and the main thread print at the
same moment, one line can land in the middle of another
("...6566...127.0.0.1 - - ..."). log() writes the whole line, break included,
in one piece.
"""
import sys


def log(text: str = ''):
    sys.stdout.write(f'{text}\n')
    sys.stdout.flush()
