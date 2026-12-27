"""Static control-flow checks for Hindsight programs."""
from collections import deque
from fractions import Fraction

from .isa import ADV, CFN, COND, IFN, OP, TFN


WAIT_TO_DRIVE_CLOCKS = 18  # docs/isa.md provisional safe single-WAIT reaction
CLOCKS_PER_TURN = 4
PATH_LIMIT = 4096


def _step_drives(word):
    return bool(word >> 26 & 7 or word >> 21 & 7)


def _wait_has_exit(word):
    return bool(word >> 9 & 15)


def _successors(address, word):
    group, fn = word >> 29, word >> 26 & 7
    following = (address + 1) & 511
    target = word & 511
    if group == OP["WAIT"] and _wait_has_exit(word):
        return {following, target}
    if group == OP["JMP"]:
        if word >> 24 & 31 == COND["always"]:
            return {following if word >> 23 & 1 else target}
        return {following, target}
    if group == OP["STEP"] and word >> 5 & 1:
        return {following, (address - (word >> 1 & 15)) & 511}
    if group == 7 or group == OP["CTL"] and fn == CFN["halt"]:
        return set()
    return {following}


def _advance(word):
    group, fn = word >> 29, word >> 26 & 7
    if group == OP["STEP"]:
        mode = word >> 12 & 3
        if mode == ADV["none"]:
            return 0
        if mode == 3:
            return word >> 6 & 63
        return None
    if group == OP["TIME"]:
        if fn == TFN["adv"]:
            return Fraction(word & 0xfffff, 16)
        if fn in (TFN["advr"], TFN["sync"], TFN["back"]):
            return None
    return 0


def check(image):
    """Yield source-located timing notes and findings for an assembled image."""
    words = image.words

    def finding(address, message, severity="warning"):
        location = image.entries[address].diagnostic
        return type(location)(location.filename, location.line, location.column, message, severity)

    for address, word in sorted(words.items()):
        group, fn = word >> 29, word >> 26 & 7
        if group == OP["JMP"] and word >> 24 & 31 == COND["txempty"]:
            yield finding(address, "txempty breaks the promise because FIFO occupancy depends on real time")
        if group == OP["IO"] and fn in (IFN["ld"], IFN["st"]):
            yield finding(address, "memory shared with another thread breaks the promise; verify exclusive ownership")
        if group == OP["TIME"] and fn == TFN["back"] and word >> 25 & 1:
            yield finding(address, "unsynchronized cross-thread BACK breaks the promise; coordinate with a FIFO")
        if group == OP["WAIT"] and not _wait_has_exit(word):
            yield finding(address, "WAIT has neither timeout nor escape and can wait forever", "note")
        if group == OP["STEP"] and _step_drives(word) and word & ((1 << 18) | (1 << 14)):
            yield finding(address, "combined STEP drive with sample or trk is always late")

    # A worklist on (address, reason) traverses all branches, including cycles.
    incoming = deque((address, "") for address in words)
    visited = set()
    unsafe = set()
    while incoming:
        address, reason = incoming.popleft()
        if (address, reason) in visited or address not in words:
            continue
        visited.add((address, reason))
        word = words[address]
        group, fn = word >> 29, word >> 26 & 7
        if group == OP["IO"] and fn == IFN["pull"]:
            reason = "PULL"
        if group == OP["TIME"]:
            if fn == TFN["back"]:
                reason = "BACK"
            elif fn == TFN["sync"]:
                reason = ""
        if group == OP["STEP"] and _step_drives(word) and reason and (address, reason) not in unsafe:
            unsafe.add((address, reason))
            yield finding(address, f"drive after {reason} with no SYNC between")
        incoming.extend((target, reason) for target in sorted(_successors(address, word)))

    next_drive = {address for address, word in words.items()
                  if word >> 29 == OP["STEP"] and _step_drives(word)}
    # Drop graph regions that cannot reach a drive before a fresh WAIT.
    can_drive = set(next_drive)
    predecessors = {}
    for address, word in words.items():
        if word >> 29 != OP["WAIT"]:
            for target in _successors(address, word):
                predecessors.setdefault(target, set()).add(address)
    frontier = deque(next_drive)
    while frontier:
        for address in predecessors.get(frontier.popleft(), ()):
            if address not in can_drive:
                can_drive.add(address)
                frontier.append(address)

    for address, word in sorted(words.items()):
        if word >> 29 != OP["WAIT"]:
            continue
        following = (address + 1) & 511
        starts = [("event", following, 0)]
        if _wait_has_exit(word):
            if word >> 16 & 1:
                starts.append(("escape", word & 511, 0))
            else:
                # The timeout is a new reference point. Unlike an event the
                # horizon must also prove that the entire interval was silent.
                starts.append(("timeout", word & 511, 0))
        for outcome, start, advance in starts:
            pending = [(start, 1, advance, frozenset())]
            uncertain_loop = False
            traversed = 0
            while pending and traversed < PATH_LIMIT:
                current, turns, advance, path = pending.pop()
                if current not in can_drive:
                    continue
                if current in path:
                    uncertain_loop = True
                    continue
                traversed += 1
                instruction = words[current]
                movement = _advance(instruction)
                advance = advance + movement if advance is not None and movement is not None else None
                if current in next_drive:
                    needed = WAIT_TO_DRIVE_CLOCKS + CLOCKS_PER_TURN * (turns - 1)
                    msg = f"WAIT {outcome} at {address:03x} to drive at {current:03x}: {turns} turns, {needed} clocks needed"
                    if advance is None:
                        yield finding(current, msg + ", advance unknown")
                    elif advance < needed:
                        yield finding(current, msg + f", {advance} clocks advance, short by {needed - advance}")
                    else:
                        yield finding(current, msg + f", {advance} clocks advance", "note")
                    continue
                pending.extend((target, turns + 1, advance, path | {current})
                               for target in sorted(_successors(current, instruction), reverse=True))
            if uncertain_loop or pending:
                yield finding(address, f"WAIT {outcome}: cyclic or large path; timing coverage is incomplete")
