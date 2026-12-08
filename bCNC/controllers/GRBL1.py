# GRBL 1.0+ motion controller plugin

import time

from ._GenericController import SPLITPAT
from ._GenericGRBL import _GenericGRBL
from CNC import CNC
import Utils

OV_FEED_100 = chr(0x90)  # Extended override commands
OV_FEED_i10 = chr(0x91)
OV_FEED_d10 = chr(0x92)
OV_FEED_i1 = chr(0x93)
OV_FEED_d1 = chr(0x94)

OV_RAPID_100 = chr(0x95)
OV_RAPID_50 = chr(0x96)
OV_RAPID_25 = chr(0x97)

OV_SPINDLE_100 = chr(0x99)
OV_SPINDLE_i10 = chr(0x9A)
OV_SPINDLE_d10 = chr(0x9B)
OV_SPINDLE_i1 = chr(0x9C)
OV_SPINDLE_d1 = chr(0x9D)

OV_SPINDLE_STOP = chr(0x9E)

OV_FLOOD_TOGGLE = chr(0xA0)
OV_MIST_TOGGLE = chr(0xA1)

TOOL_ACK = b"\xa3"  # grblHAL: tool change acknowledged (realtime command)


class Controller(_GenericGRBL):
    def __init__(self, master):
        self.gcode_case = 0
        self.has_override = True
        self.master = master
        self._ovWait = (None, 0)  # Ov reported when stepping, until when

    def initController(self):
        # Until a status report (Bf) tells the size of its buffer
        self.rx_buffer_size = type(self).rx_buffer_size
        super().initController()

    def jog(self, direction):
        # GRBL limits the feed to the max rate of each axis
        feed = Utils.getFloat("Control", "jograte", 100000)
        self.master.sendGCode(f"$J=G91 {direction} {CNC.fmt('F', feed)}")

    def toolChangeAck(self):
        # grblHAL puts aside the lines after M6 and accepts commands of the
        # user (jog, $TPW...) until the cycle start of the tool change
        self.master.serial_write(TOOL_ACK)

    def overrideSet(self):
        # The Ov of the status report lags the steps written: the next step
        # waits for it to change (5 s at most, FluidNC reports it rarely),
        # a step decided from a stale value overshot (160% instead of 150%)
        reported = (CNC.vars["OvFeed"], CNC.vars["OvRapid"],
                    CNC.vars["OvSpindle"])
        if reported == self._ovWait[0] and time.time() < self._ovWait[1]:
            return
        # Check feed
        diff = CNC.vars["_OvFeed"] - CNC.vars["OvFeed"]
        if diff == 0:
            pass
        elif CNC.vars["_OvFeed"] == 100:
            self.master.serial_write(OV_FEED_100)
        elif diff >= 10:
            self.master.serial_write(OV_FEED_i10)
        elif diff <= -10:
            self.master.serial_write(OV_FEED_d10)
        elif diff >= 1:
            self.master.serial_write(OV_FEED_i1)
        elif diff <= -1:
            self.master.serial_write(OV_FEED_d1)
        # Check rapid
        target = CNC.vars["_OvRapid"]
        current = CNC.vars["OvRapid"]
        if target == current:
            pass
        elif target == 100:
            self.master.serial_write(OV_RAPID_100)
        # FIXME: GRBL protocol does not specify 75% override command at all
        elif target == 75:
            self.master.serial_write(
                OV_RAPID_50
            )
        elif target == 50:
            self.master.serial_write(OV_RAPID_50)
        elif target == 25:
            self.master.serial_write(OV_RAPID_25)
        # Check Spindle
        diff = CNC.vars["_OvSpindle"] - CNC.vars["OvSpindle"]
        if diff == 0:
            pass
        elif CNC.vars["_OvSpindle"] == 100:
            self.master.serial_write(OV_SPINDLE_100)
        elif diff >= 10:
            self.master.serial_write(OV_SPINDLE_i10)
        elif diff <= -10:
            self.master.serial_write(OV_SPINDLE_d10)
        elif diff >= 1:
            self.master.serial_write(OV_SPINDLE_i1)
        elif diff <= -1:
            self.master.serial_write(OV_SPINDLE_d1)
        # Again after the next report until feed and spindle are reached
        # (rapid has a single step, its 75% is never reached)
        CNC.vars["_OvChanged"] = (
            CNC.vars["_OvFeed"] != CNC.vars["OvFeed"]
            or CNC.vars["_OvSpindle"] != CNC.vars["OvSpindle"])
        self._ovWait = (reported if CNC.vars["_OvChanged"] else None,
                        time.time() + 5.0)

    def parseBracketAngle(self, line, cline):
        self.master.sio_status = False
        fields = line[1:-1].split("|")
        CNC.vars["pins"] = ""

        # Report if state has changed
        if (
            CNC.vars["state"] != fields[0]
            or self.master.runningPrev != self.master.running
        ):
            self.master.controllerStateChange(fields[0])
        self.master.runningPrev = self.master.running

        self.displayState(fields[0])

        for field in fields[1:]:
            word = SPLITPAT.split(field)
            if word[0] == "MPos":
                try:
                    CNC.vars["mx"] = float(word[1])
                    CNC.vars["my"] = float(word[2])
                    CNC.vars["mz"] = float(word[3])
                    CNC.vars["wx"] = round(
                        CNC.vars["mx"] - CNC.vars["wcox"], CNC.digits
                    )
                    CNC.vars["wy"] = round(
                        CNC.vars["my"] - CNC.vars["wcoy"], CNC.digits
                    )
                    CNC.vars["wz"] = round(
                        CNC.vars["mz"] - CNC.vars["wcoz"], CNC.digits
                    )
                    if len(word) > 4:
                        CNC.vars["ma"] = float(word[4])
                        CNC.vars["wa"] = round(
                            CNC.vars["ma"] - CNC.vars["wcoa"], CNC.digits
                        )
                    if len(word) > 5:
                        CNC.vars["mb"] = float(word[5])
                        CNC.vars["wb"] = round(
                            CNC.vars["mb"] - CNC.vars["wcob"], CNC.digits
                        )
                    if len(word) > 6:
                        CNC.vars["mc"] = float(word[6])
                        CNC.vars["wc"] = round(
                            CNC.vars["mc"] - CNC.vars["wcoc"], CNC.digits
                        )
                    self.master._posUpdate = True
                except (ValueError, IndexError):
                    CNC.vars["state"] = f"Garbage receive {word[0]}: {line}"
                    self.master.log.put(
                        (self.master.MSG_RECEIVE, CNC.vars["state"]))
                    break
            elif word[0] == "F":
                try:
                    CNC.vars["curfeed"] = float(word[1])
                except (ValueError, IndexError):
                    CNC.vars["state"] = f"Garbage receive {word[0]}: {line}"
                    self.master.log.put(
                        (self.master.MSG_RECEIVE, CNC.vars["state"]))
                    break
            elif word[0] == "FS":
                try:
                    CNC.vars["curfeed"] = float(word[1])
                    CNC.vars["curspindle"] = float(word[2])
                except (ValueError, IndexError):
                    CNC.vars["state"] = f"Garbage receive {word[0]}: {line}"
                    self.master.log.put(
                        (self.master.MSG_RECEIVE, CNC.vars["state"]))
                    break
            elif word[0] == "Bf":
                try:
                    CNC.vars["planner"] = int(word[1])
                    CNC.vars["rxbytes"] = int(word[2])
                    # Nothing sent waits for its ok: the free bytes are
                    # the size of the buffer (1023 on grblHAL, not 128)
                    if not cline and CNC.vars["rxbytes"] > 0:
                        self.rx_buffer_size = CNC.vars["rxbytes"]
                except (ValueError, IndexError):
                    CNC.vars["state"] = f"Garbage receive {word[0]}: {line}"
                    self.master.log.put(
                        (self.master.MSG_RECEIVE, CNC.vars["state"]))
                    break
            elif word[0] == "Ov":
                try:
                    CNC.vars["OvFeed"] = int(word[1])
                    CNC.vars["OvRapid"] = int(word[2])
                    CNC.vars["OvSpindle"] = int(word[3])
                except (ValueError, IndexError):
                    CNC.vars["state"] = f"Garbage receive {word[0]}: {line}"
                    self.master.log.put(
                        (self.master.MSG_RECEIVE, CNC.vars["state"]))
                    break
            elif word[0] == "WCO":
                try:
                    CNC.vars["wcox"] = float(word[1])
                    CNC.vars["wcoy"] = float(word[2])
                    CNC.vars["wcoz"] = float(word[3])

                    if len(word) > 4:
                        CNC.vars["wcoa"] = float(word[4])
                    if len(word) > 5:
                        CNC.vars["wcob"] = float(word[5])
                    if len(word) > 6:
                        CNC.vars["wcoc"] = float(word[6])
                except (ValueError, IndexError):
                    CNC.vars["state"] = f"Garbage receive {word[0]}: {line}"
                    self.master.log.put(
                        (self.master.MSG_RECEIVE, CNC.vars["state"]))
                    break
            elif word[0] == "Pn":
                try:
                    CNC.vars["pins"] = word[1]
                    if "S" in word[1]:
                        if (CNC.vars["state"] == "Idle"
                                and not self.master.running):
                            print("Stream requested by CYCLE START "
                                  + "machine button")
                            self.master._cycleStartRun = True
                        else:
                            print(
                                "Ignoring machine stream request, "
                                + "because of state: ",
                                CNC.vars["state"],
                                self.master.running,
                            )
                except (ValueError, IndexError):
                    break

        # grblHAL waits in the Tool state for a manual tool change (#1602).
        # Jogging (or its feed hold) of the user during it reports Jog (Hold),
        # the change ends with any other state (cycle start, reset, alarm)
        main_state = fields[0].split(":")[0]
        if main_state == "Tool":
            self.master._toolChange = True
        elif main_state not in ("Jog", "Hold"):
            self.master._toolChange = False

        # Machine is Idle buffer is empty stop waiting and go on
        if (
            self.master.sio_wait
            and not cline
            and main_state not in ("Run", "Jog", "Hold", "Tool")
        ):
            self.master.sio_wait = False
            self.master._gcount += 1

    def parseBracketSquare(self, line):
        try:
            word = SPLITPAT.split(line[1:-1])
            # [PRB:x,y,z:0] is the stale position of a failed probe
            if word[0] == "PRB" and word[-1] != "0":
                CNC.vars["prbx"] = float(word[1])
                CNC.vars["prby"] = float(word[2])
                CNC.vars["prbz"] = float(word[3])
                self.master.gcode.probe.add(
                    CNC.vars["prbx"] - CNC.vars["wcox"],
                    CNC.vars["prby"] - CNC.vars["wcoy"],
                    CNC.vars["prbz"] - CNC.vars["wcoz"],
                )
                self.master._probeUpdate = True
                CNC.vars[word[0]] = word[1:]
            if word[0] == "G92":
                CNC.vars["G92X"] = float(word[1])
                CNC.vars["G92Y"] = float(word[2])
                CNC.vars["G92Z"] = float(word[3])
                if len(word) > 4:
                    CNC.vars["G92A"] = float(word[4])
                if len(word) > 5:
                    CNC.vars["G92B"] = float(word[5])
                if len(word) > 6:
                    CNC.vars["G92C"] = float(word[6])
                CNC.vars[word[0]] = word[1:]
                self.master._gUpdate = True
            if word[0] == "G28":
                CNC.vars["G28X"] = float(word[1])
                CNC.vars["G28Y"] = float(word[2])
                CNC.vars["G28Z"] = float(word[3])
                CNC.vars[word[0]] = word[1:]
                self.master._gUpdate = True
            if word[0] == "G30":
                CNC.vars["G30X"] = float(word[1])
                CNC.vars["G30Y"] = float(word[2])
                CNC.vars["G30Z"] = float(word[3])
                CNC.vars[word[0]] = word[1:]
                self.master._gUpdate = True
            elif word[0] == "GC":
                CNC.vars["G"] = word[1].split()
                CNC.updateG()
                self.master._gUpdate = True
            elif word[0] == "TLO":
                # [TLO:z] or [TLO:x,y,z] (grblHAL), Z is always last
                CNC.vars[word[0]] = word[-1]
                self.master._probeUpdate = True
                self.master._gUpdate = True
            elif word[0] == "MSG" and self.master._toolChange:
                # Show what grblHAL says during the tool change, e.g. on a
                # cycle start before the touch off: "Perform a probe with
                # $TPW first!"
                self.master._msg = line[5:-1].strip()
                CNC.vars[word[0]] = word[1:]
            else:
                CNC.vars[word[0]] = word[1:]
        except (ValueError, IndexError):
            return False
        return True
