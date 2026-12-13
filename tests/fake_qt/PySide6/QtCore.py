class _BoundSignal:
    def __init__(self):
        self._slots = []
    def connect(self, slot):
        self._slots.append(slot)
    def emit(self, *args):
        for s in list(self._slots):
            s(*args)


class Signal:
    def __init__(self, *types):
        self._name = None
    def __set_name__(self, owner, name):
        self._name = "_sig_" + name
    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        sig = obj.__dict__.get(self._name)
        if sig is None:
            sig = obj.__dict__[self._name] = _BoundSignal()
        return sig


class QObject:
    def __init__(self, parent=None):
        pass
