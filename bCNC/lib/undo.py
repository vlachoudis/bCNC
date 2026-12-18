# SPDX-License-Identifier: GPL-2.0-only
# SPDX-FileCopyrightText: 2014 European Organization for Nuclear Research (CERN)
# SPDX-FileCopyrightText: 2014-2017 @vlachoudis Vasilis Vlachoudis <Vasilis.Vlachoudis@cern.ch>
# SPDX-FileCopyrightText: 2018-2027 @harvie Tomas Mudrunka

# =============================================================================
# Undo Redo Class
# =============================================================================
class UndoRedo:
    # -----------------------------------------------------------------------
    def __init__(self):
        self.undoList = []
        self.redoList = []
        # Optional editor state (e.g. selection) kept along each entry:
        # the state before the change for undo, after it for redo
        self.undoState = []
        self.redoState = []
        self.getState = None  # callable returning the current state

    # -----------------------------------------------------------------------
    def reset(self):
        del self.undoList[:]
        del self.redoList[:]
        del self.undoState[:]
        del self.redoState[:]

    # -----------------------------------------------------------------------
    def _state(self):
        return self.getState() if self.getState is not None else None

    # -----------------------------------------------------------------------
    # Add undoinfo as (msg, func/list, args)
    # -----------------------------------------------------------------------
    def add(self, undoinfo, msg=None):
        if not undoinfo:
            return
        if msg is not None:
            if isinstance(undoinfo[0], str):
                # replace message
                undoinfo = (msg,) + undoinfo[1:]
            elif isinstance(undoinfo, tuple):
                undoinfo = (msg,) + undoinfo
            else:
                undoinfo = (msg, undoinfo)
            f = 1
        else:
            f = int(isinstance(undoinfo[0], str))
        assert (
            isinstance(undoinfo, list)
            or callable(undoinfo[f])
            or isinstance(undoinfo[f], list)
        )
        self.undoList.append(undoinfo)
        self.undoState.append(self._state())
        del self.redoList[:]
        del self.redoState[:]

    # -----------------------------------------------------------------------
    # Split the undoinfo into [msg, ]func/list [, args]
    # msg may be missing; accept str/bytes
    # func can be a list or an executable
    # if func is a list then there are no args
    # @return always a tuple of 3 with msg, func, args
    # -----------------------------------------------------------------------
    @staticmethod
    def _split(undoinfo):
        if isinstance(undoinfo, list):
            return None, undoinfo, None
        elif undoinfo[0] is None or isinstance(undoinfo[0], str):
            assert callable(undoinfo[1]) or isinstance(undoinfo[1], list)
            return undoinfo[0], undoinfo[1], undoinfo[2:]
        else:
            assert callable(undoinfo[0]) or isinstance(undoinfo[0], list)
            return None, undoinfo[0], undoinfo[1:]

    # -----------------------------------------------------------------------
    # Execute the undoinfo and return the redoinfo
    # -----------------------------------------------------------------------
    def _execute(self, undoinfo):
        if undoinfo is None:
            return None
        msg, func, args = UndoRedo._split(undoinfo)
        if isinstance(func, list):
            redolist = []
            while func:
                redolist.append(self._execute(func.pop()))
            if msg:
                return msg, redolist
            else:
                return redolist
        else:
            redoinfo = func(*args)
            if isinstance(redoinfo[0], str):
                return redoinfo
            elif msg:
                return (msg,) + redoinfo
            else:
                return redoinfo

    # -----------------------------------------------------------------------
    # Undo the last change
    # @return the state saved before that change (None if not tracked)
    # -----------------------------------------------------------------------
    def undo(self):
        if not self.undoList:
            return None
        current = self._state()
        state = self.undoState.pop()
        self.redoList.append(self._execute(self.undoList.pop()))
        self.redoState.append(current)
        return state

    # -----------------------------------------------------------------------
    # Redo the last undone change
    # @return the state saved when it was undone (None if not tracked)
    # -----------------------------------------------------------------------
    def redo(self):
        if not self.redoList:
            return None
        current = self._state()
        state = self.redoState.pop()
        self.undoList.append(self._execute(self.redoList.pop()))
        self.undoState.append(current)
        return state

    # -----------------------------------------------------------------------
    def canUndo(self):
        return bool(self.undoList)

    # -----------------------------------------------------------------------
    def canRedo(self):
        return bool(self.redoList)

    # -----------------------------------------------------------------------
    def undoText(self):
        u = self.undoList[-1]
        if isinstance(u[0], str):
            return u[0]
        else:
            return "undo"

    # -----------------------------------------------------------------------
    def undoTextList(self):
        lst = []
        for u in self.undoList:
            if isinstance(u[0], str):
                lst.append(u[0])
            else:
                lst.append("undo")
        lst.reverse()
        return lst
