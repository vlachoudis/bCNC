import queue

from Sender import Sender


class MockGCode:
    class Probe:
        def __init__(self):
            self.points = []

        def add(self, x, y, z):
            self.points.append((x, y, z))

    def __init__(self):
        self.probe = self.Probe()


class MockSender:
    """The part of the Sender a controller plugin uses, without a port.
    The reports of the plugin are the ones of the Sender."""

    MSG_OK = Sender.MSG_OK
    MSG_ERROR = Sender.MSG_ERROR
    MSG_RECEIVE = Sender.MSG_RECEIVE

    status = Sender.status
    ack = Sender.ack
    error = Sender.error
    controllerReset = Sender.controllerReset
    probed = Sender.probed
    cycleStart = Sender.cycleStart
    pause = Sender.pause
    softReset = Sender.softReset
    _purging = Sender._purging

    def purgeController(self):  # at once, without the ticks of its waits
        Sender.purgeController(self)
        for _ in self._purge:
            pass

    def __init__(self):
        self._alarm = False
        self._msg = None
        self.sio_wait = False
        self.sio_status = False
        self.log = queue.Queue()
        self.gcode = MockGCode()
        self.mcontrol = None  # the plugin tested, see attach()
        self.sline = []
        self._acked = 0
        self.running = False
        self.cleanAfter = False
        self.runningPrev = False
        self._posUpdate = False
        self._probeUpdate = False
        self._gUpdate = False
        self._cycleStartRun = False
        self._purge = None
        self._held = []
        self._rejected = []
        self._toolChange = False
        self._pause = False
        self._stop = False
        self.serial = None
        self.written = []

    def attach(self, controller):
        self.mcontrol = controller
        return controller

    def abort(self):  # Sender.abort() while a program is executing
        self._stop = True

    def serial_write(self, data):
        self.written.append(data)

    def sendGCode(self, cmd):
        self.written.append(cmd)
